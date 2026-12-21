//! OpenQASM canonicalizer for outbound job payloads.
//!
//! OpenQASM 3 headers, `qubit`/`bit` declarations, and `c = measure q`
//! assignments become OpenQASM 2. `cnot` becomes `cx` with the same control,
//! target order. Parameterless `s` and `sdg` become `rz(pi/2)` and `rz(-pi/2)`.
//! Gate angles accept decimal literals, scientific notation, and arithmetic
//! `pi` expressions.

use std::collections::BTreeMap;

use thiserror::Error;

/// A parsed gate after alias and angle normalization.
#[derive(Debug, Clone, PartialEq)]
pub struct QasmGate {
    pub name: String,
    pub qubits: Vec<QubitRef>,
    pub parameters: Vec<f64>,
}

/// One quantum operand, still named by its register.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QubitRef {
    pub register: String,
    pub index: u32,
    /// Flat index: declaration offset plus the local register index.
    pub global: u32,
}

#[derive(Debug, Error, Clone, PartialEq, Eq)]
pub enum QasmError {
    #[error("malformed angle expression '{0}'")]
    Angle(String),
    #[error("malformed target qubit '{0}'")]
    Target(String),
}

struct QuantumReg {
    name: String,
    length: u32,
    offset: u32,
}

/// Rewrite OpenQASM 3 syntax, gate aliases, and angle expressions.
pub fn canonicalize_qasm(source: &str) -> Result<String, QasmError> {
    let lines = prepare_lines(source)?;
    let (quantum, classical) = collect_registers(&lines);
    let mut out = Vec::with_capacity(lines.len());
    for line in &lines {
        out.push(canonicalize_line(line, &quantum, &classical)?);
    }
    Ok(finish(source, &out))
}

/// Gates in source order, after the same normalization `canonicalize_qasm` applies.
pub fn qasm_gates(source: &str) -> Result<Vec<QasmGate>, QasmError> {
    let lines = prepare_lines(source)?;
    let (quantum, classical) = collect_registers(&lines);
    let mut gates = Vec::new();
    for line in &lines {
        let code = statement_code(line);
        if !code.is_empty() && rewrite_measure(code, &quantum, &classical)?.is_some() {
            continue;
        }
        if let Some(gate) = parse_gate_line(line, &quantum)? {
            gates.push(gate);
        }
    }
    Ok(gates)
}

/// Compacted OpenQASM plus the physical ids that still carry calibration.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompactedQasm {
    pub qasm: String,
    /// Sorted device qubit ids for the compacted wires. Empty when the program has no computational gates.
    pub physical_qubits: Vec<u32>,
}

/// Drop idle wires from a wide hardware register and renumber the rest to `0..k`.
///
/// `delay` and `barrier` do not keep a wire alive and are removed when a wire is
/// dropped. Classical bit indices on `measure ... -> c[m]` stay as written.
/// A register that already uses every declared wire is returned unchanged.
pub fn compact_idle_qasm(source: &str) -> Result<CompactedQasm, QasmError> {
    let canonical = canonicalize_qasm(source)?;
    let lines = split_statements(&canonical);
    let (quantum, _) = collect_registers(&lines);
    if quantum.len() != 1 {
        return Ok(CompactedQasm {
            qasm: canonical,
            physical_qubits: Vec::new(),
        });
    }
    let register = &quantum[0];
    let mut active = Vec::new();
    for line in &lines {
        let code = statement_code(line);
        if code.is_empty() || !counts_as_active(code) {
            continue;
        }
        for index in named_indices(code, &register.name) {
            if !active.contains(&index) {
                active.push(index);
            }
        }
    }
    active.sort_unstable();
    let already_dense = !active.is_empty()
        && active.len() as u32 == register.length
        && active
            .iter()
            .enumerate()
            .all(|(index, qubit)| *qubit == index as u32);
    if active.is_empty() || already_dense {
        return Ok(CompactedQasm {
            qasm: canonical,
            physical_qubits: active,
        });
    }
    let map: BTreeMap<u32, u32> = active
        .iter()
        .enumerate()
        .map(|(index, qubit)| (*qubit, index as u32))
        .collect();
    let mut rewritten = Vec::with_capacity(lines.len());
    for line in &lines {
        let code = statement_code(line);
        if code.is_empty() {
            rewritten.push(line.clone());
            continue;
        }
        let opcode = opcode_name(code);
        if opcode == "barrier" || opcode == "delay" {
            continue;
        }
        if opcode == "qreg" {
            let mut parts = code.split_whitespace();
            let _kind = parts.next();
            let decl = parts.next().unwrap_or("");
            if parts.next().is_none() {
                if let Some((name, _)) = split_index(decl) {
                    if name == register.name {
                        rewritten.push(format!("qreg {}[{}];", register.name, active.len()));
                        continue;
                    }
                }
            }
        }
        rewritten.push(rewrite_named(line, &register.name, &map));
    }
    Ok(CompactedQasm {
        qasm: finish(&canonical, &rewritten),
        physical_qubits: active,
    })
}

fn opcode_name(code: &str) -> String {
    let head = code.split([' ', '(']).next().unwrap_or("").trim();
    head.to_ascii_lowercase()
}

fn counts_as_active(code: &str) -> bool {
    !matches!(
        opcode_name(code).as_str(),
        "openqasm" | "include" | "qreg" | "creg" | "barrier" | "delay" | "gate" | "if" | "opaque"
    )
}

fn named_indices(code: &str, name: &str) -> Vec<u32> {
    let mut found = Vec::new();
    let bytes = code.as_bytes();
    let name_bytes = name.as_bytes();
    let mut cursor = 0;
    while cursor < bytes.len() {
        if bytes[cursor..].starts_with(name_bytes) && boundary_before(bytes, cursor) {
            let open = cursor + name_bytes.len();
            if bytes.get(open) == Some(&b'[') {
                let start = open + 1;
                let mut end = start;
                while end < bytes.len() && bytes[end].is_ascii_digit() {
                    end += 1;
                }
                if end > start && bytes.get(end) == Some(&b']') {
                    if let Ok(index) = code[start..end].parse::<u32>() {
                        found.push(index);
                    }
                    cursor = end + 1;
                    continue;
                }
            }
        }
        cursor += 1;
    }
    found
}

fn boundary_before(bytes: &[u8], cursor: usize) -> bool {
    cursor == 0 || {
        let prev = bytes[cursor - 1];
        !prev.is_ascii_alphanumeric() && prev != b'_'
    }
}

fn rewrite_named(line: &str, name: &str, map: &BTreeMap<u32, u32>) -> String {
    let bytes = line.as_bytes();
    let name_bytes = name.as_bytes();
    let mut out = String::with_capacity(line.len());
    let mut cursor = 0;
    while cursor < bytes.len() {
        if bytes[cursor..].starts_with(name_bytes) && boundary_before(bytes, cursor) {
            let open = cursor + name_bytes.len();
            if bytes.get(open) == Some(&b'[') {
                let start = open + 1;
                let mut end = start;
                while end < bytes.len() && bytes[end].is_ascii_digit() {
                    end += 1;
                }
                if end > start && bytes.get(end) == Some(&b']') {
                    if let Ok(index) = line[start..end].parse::<u32>() {
                        if let Some(dense) = map.get(&index) {
                            out.push_str(name);
                            out.push('[');
                            out.push_str(&dense.to_string());
                            out.push(']');
                            cursor = end + 1;
                            continue;
                        }
                    }
                }
            }
        }
        out.push(bytes[cursor] as char);
        cursor += 1;
    }
    out
}

fn finish(source: &str, lines: &[String]) -> String {
    let mut text = lines.join("\n");
    if source.ends_with('\n') || !text.is_empty() {
        text.push('\n');
    }
    text
}

/// Statements end at `;` or a closing `}` only when braces, parentheses,
/// quotes, and comments are all closed. A `gate ... { ... }` block stays one
/// statement, so formal arguments inside the body are not circuit wires.
fn split_statements(source: &str) -> Vec<String> {
    let bytes = source.as_bytes();
    let mut out = Vec::new();
    let mut buf = String::new();
    let mut index = 0;
    let mut brace = 0i32;
    let mut paren = 0i32;
    let mut quote: Option<u8> = None;
    let mut line_comment = false;
    let mut block_comment = false;
    let emit = |buf: &mut String, out: &mut Vec<String>| {
        let trimmed = buf.trim();
        if !trimmed.is_empty() {
            out.push(trimmed.to_owned());
        }
        buf.clear();
    };
    while index < bytes.len() {
        let byte = bytes[index];
        if line_comment {
            if byte == b'\n' {
                line_comment = false;
            }
            index += 1;
            continue;
        }
        if block_comment {
            if byte == b'*' && bytes.get(index + 1) == Some(&b'/') {
                index += 2;
                block_comment = false;
                continue;
            }
            index += 1;
            continue;
        }
        if let Some(mark) = quote {
            buf.push(byte as char);
            if byte == mark {
                quote = None;
            }
            index += 1;
            continue;
        }
        if byte == b'/' && bytes.get(index + 1) == Some(&b'/') && brace == 0 && paren == 0 {
            line_comment = true;
            index += 2;
            continue;
        }
        if byte == b'/' && bytes.get(index + 1) == Some(&b'*') {
            block_comment = true;
            index += 2;
            continue;
        }
        if byte == b'"' || byte == b'\'' {
            quote = Some(byte);
            buf.push(byte as char);
            index += 1;
            continue;
        }
        if byte == b'{' {
            brace += 1;
            buf.push('{');
            index += 1;
            continue;
        }
        if byte == b'}' {
            if brace > 0 {
                brace -= 1;
            }
            buf.push('}');
            index += 1;
            if brace == 0 && paren == 0 {
                if bytes.get(index) == Some(&b';') {
                    buf.push(';');
                    index += 1;
                }
                emit(&mut buf, &mut out);
            }
            continue;
        }
        if byte == b'(' {
            paren += 1;
            buf.push('(');
            index += 1;
            continue;
        }
        if byte == b')' {
            if paren > 0 {
                paren -= 1;
            }
            buf.push(')');
            index += 1;
            continue;
        }
        if byte == b';' && brace == 0 && paren == 0 {
            buf.push(';');
            index += 1;
            emit(&mut buf, &mut out);
            continue;
        }
        if byte == b'\n' && brace == 0 && paren == 0 {
            index += 1;
            continue;
        }
        buf.push(byte as char);
        index += 1;
    }
    emit(&mut buf, &mut out);
    out
}

fn prepare_lines(source: &str) -> Result<Vec<String>, QasmError> {
    let mut lines = Vec::new();
    let mut oq3 = false;
    let mut has_qelib = false;
    for raw in split_statements(source) {
        let line = raw.trim_end_matches('\r');
        let code = statement_code(line);
        if code.is_empty() {
            lines.push(line.to_owned());
            continue;
        }
        if let Some((header, is_oq3)) = rewrite_header(code) {
            oq3 |= is_oq3;
            lines.push(header);
            continue;
        }
        if let Some((include, std)) = rewrite_include(code) {
            has_qelib |= std;
            lines.push(include);
            continue;
        }
        if let Some(decl) = rewrite_typed_decl(code)? {
            lines.push(decl);
            continue;
        }
        lines.push(line.to_owned());
    }
    if oq3 && !has_qelib {
        if let Some(pos) = lines.iter().position(|line| line.starts_with("OPENQASM ")) {
            lines.insert(pos + 1, "include \"qelib1.inc\";".to_owned());
        }
    }
    Ok(lines)
}

fn collect_registers(lines: &[String]) -> (Vec<QuantumReg>, Vec<QuantumReg>) {
    let mut quantum = Vec::new();
    let mut classical = Vec::new();
    let mut quantum_at = 0u32;
    let mut classical_at = 0u32;
    for line in lines {
        let code = statement_code(line);
        let mut parts = code.split_whitespace();
        let kind = parts.next().unwrap_or("").to_ascii_lowercase();
        let Some(decl) = parts.next() else {
            continue;
        };
        if parts.next().is_some() {
            continue;
        }
        let Some((name, length)) = split_index(decl) else {
            continue;
        };
        if kind == "qreg" {
            quantum.push(QuantumReg { name, length, offset: quantum_at });
            quantum_at = quantum_at.saturating_add(length);
        } else if kind == "creg" {
            classical.push(QuantumReg { name, length, offset: classical_at });
            classical_at = classical_at.saturating_add(length);
        }
    }
    (quantum, classical)
}

fn canonicalize_line(
    line: &str,
    quantum: &[QuantumReg],
    classical: &[QuantumReg],
) -> Result<String, QasmError> {
    let code = statement_code(line);
    if code.is_empty() {
        return Ok(line.to_owned());
    }
    if opcode_name(code) == "gate" {
        return Ok(line.trim().to_owned());
    }
    if opcode_name(code) == "if" {
        if let Some(body) = conditioned_body(code) {
            if is_whole_register_measure(body) {
                if let Some(expanded) = rewrite_measure(body, quantum, classical)? {
                    return Ok(expanded);
                }
            }
        }
        return Ok(line.trim().to_owned());
    }
    if let Some(measure) = rewrite_measure(code, quantum, classical)? {
        return Ok(measure);
    }
    if let Some(gate) = parse_gate_line(line, quantum)? {
        return Ok(format_gate(&gate));
    }
    Ok(line.to_owned())
}

fn statement_code(line: &str) -> &str {
    strip_comment(line).trim().trim_end_matches(';').trim()
}

fn keyword_rest<'a>(code: &'a str, keyword: &str) -> Option<&'a str> {
    if code.len() < keyword.len() || !code[..keyword.len()].eq_ignore_ascii_case(keyword) {
        return None;
    }
    let rest = &code[keyword.len()..];
    if rest.starts_with(|ch: char| ch.is_ascii_alphanumeric() || ch == '_') {
        return None;
    }
    Some(rest)
}

fn rewrite_header(code: &str) -> Option<(String, bool)> {
    let rest = keyword_rest(code, "openqasm")?;
    let version = rest.trim().trim_end_matches(';').trim();
    Some(("OPENQASM 2.0;".to_owned(), version.starts_with('3')))
}

fn rewrite_include(code: &str) -> Option<(String, bool)> {
    let rest = keyword_rest(code, "include")?.trim();
    let path = rest.trim_matches(|ch| ch == '"' || ch == '\'');
    let std = path.eq_ignore_ascii_case("stdgates.inc") || path.eq_ignore_ascii_case("qelib1.inc");
    let line = if std {
        "include \"qelib1.inc\";".to_owned()
    } else {
        format!("include {rest};")
    };
    Some((line, std))
}

fn rewrite_typed_decl(code: &str) -> Result<Option<String>, QasmError> {
    let (kind, rest) = if let Some(rest) = keyword_rest(code, "qubit") {
        ("qreg", rest.trim_start())
    } else if let Some(rest) = keyword_rest(code, "bit") {
        ("creg", rest.trim_start())
    } else {
        return Ok(None);
    };
    let (length, name_src) = if let Some(rest) = rest.strip_prefix('[') {
        let Some(close) = rest.find(']') else {
            return Err(QasmError::Target(code.to_owned()));
        };
        let length = rest[..close]
            .trim()
            .parse::<u32>()
            .map_err(|_| QasmError::Target(code.to_owned()))?;
        if length == 0 {
            return Err(QasmError::Target(code.to_owned()));
        }
        (length, rest[close + 1..].trim_start())
    } else {
        (1, rest)
    };
    let Some((name, trailing)) = take_ident(name_src) else {
        return Err(QasmError::Target(code.to_owned()));
    };
    if !trailing.is_empty() {
        return Err(QasmError::Target(code.to_owned()));
    }
    Ok(Some(format!("{kind} {name}[{length}];")))
}

fn take_ident(token: &str) -> Option<(&str, &str)> {
    let token = token.trim_start();
    let mut chars = token.chars();
    let first = chars.next()?;
    if !first.is_ascii_alphabetic() && first != '_' {
        return None;
    }
    let mut len = first.len_utf8();
    for ch in chars {
        if ch.is_ascii_alphanumeric() || ch == '_' {
            len += ch.len_utf8();
        } else {
            break;
        }
    }
    Some((&token[..len], token[len..].trim_start()))
}

fn rewrite_measure(
    code: &str,
    quantum: &[QuantumReg],
    classical: &[QuantumReg],
) -> Result<Option<String>, QasmError> {
    if let Some((lhs, rhs)) = code.split_once('=') {
        let rhs = rhs.trim();
        let Some(target) = keyword_rest(rhs, "measure") else {
            return Ok(None);
        };
        let target = target.trim().trim_end_matches(';').trim();
        let lhs = lhs.trim();
        if target.is_empty() || lhs.is_empty() {
            return Err(QasmError::Target(code.to_owned()));
        }
        return Ok(Some(finish_measure_pair(target, lhs, quantum, classical)?));
    }
    let Some(rest) = keyword_rest(code, "measure") else {
        return Ok(None);
    };
    let rest = rest.trim();
    if rest.is_empty() {
        return Err(QasmError::Target(code.to_owned()));
    }
    if let Some((qubit, clbit)) = rest.split_once("->") {
        let qubit = qubit.trim();
        let clbit = clbit.trim().trim_end_matches(';').trim();
        if qubit.is_empty() || clbit.is_empty() {
            return Err(QasmError::Target(code.to_owned()));
        }
        return Ok(Some(finish_measure_pair(qubit, clbit, quantum, classical)?));
    }
    check_endpoint(rest, quantum)?;
    Ok(Some(format!("measure {rest};")))
}

fn conditioned_body(code: &str) -> Option<&str> {
    let rest = keyword_rest(code, "if")?.trim_start();
    if !rest.starts_with('(') {
        return None;
    }
    let mut depth = 0i32;
    for (offset, ch) in rest.char_indices() {
        match ch {
            '(' => depth += 1,
            ')' => {
                depth -= 1;
                if depth == 0 {
                    return Some(rest[offset + ch.len_utf8()..].trim());
                }
            }
            _ => {}
        }
    }
    None
}

fn is_whole_register_measure(code: &str) -> bool {
    let code = code.trim().trim_end_matches(';').trim();
    let Some(rest) = keyword_rest(code, "measure") else {
        return false;
    };
    let Some((qubit, clbit)) = rest.split_once("->") else {
        return false;
    };
    let qubit = qubit.trim();
    let clbit = clbit.trim().trim_end_matches(';').trim();
    !qubit.is_empty() && !clbit.is_empty() && split_index(qubit).is_none() && split_index(clbit).is_none()
}

fn finish_measure_pair(
    qubit: &str,
    clbit: &str,
    quantum: &[QuantumReg],
    classical: &[QuantumReg],
) -> Result<String, QasmError> {
    if split_index(qubit).is_none() && split_index(clbit).is_none() {
        let qreg = quantum.iter().find(|item| item.name == qubit);
        let creg = classical.iter().find(|item| item.name == clbit);
        return match (qreg, creg) {
        (Some(qreg), Some(creg)) if qreg.length == creg.length => {
            let lines = (0..qreg.length)
                .map(|index| format!("measure {}[{index}] -> {}[{index}];", qreg.name, creg.name))
                .collect::<Vec<_>>();
            Ok(lines.join("\n"))
        }
        (Some(_), Some(_)) => Err(QasmError::Target(format!(
            "broadcast measure {qubit} -> {clbit} widths differ"
        ))),
        _ => Err(QasmError::Target(
            "broadcast measure register is not declared".to_owned(),
        )),
    };
    }
    check_endpoint(qubit, quantum)?;
    check_endpoint(clbit, classical)?;
    Ok(format!("measure {qubit} -> {clbit};"))
}

fn check_endpoint(token: &str, registers: &[QuantumReg]) -> Result<(), QasmError> {
    if let Some((name, index)) = split_index(token) {
        if let Some(register) = registers.iter().find(|item| item.name == name) {
            if index >= register.length {
                return Err(QasmError::Target(token.to_owned()));
            }
        }
        return Ok(());
    }
    if registers.is_empty() || registers.iter().any(|item| item.name == token) {
        return Ok(());
    }
    Err(QasmError::Target(token.to_owned()))
}

fn parse_gate_line(line: &str, registers: &[QuantumReg]) -> Result<Option<QasmGate>, QasmError> {
    let code = strip_comment(line).trim().trim_end_matches(';').trim();
    if code.is_empty() {
        return Ok(None);
    }
    let (call, args) = split_call(code);
    let opcode = opcode_name(call);
    if matches!(
        opcode.as_str(),
        "openqasm" | "include" | "qreg" | "creg" | "barrier" | "measure" | "reset" | "gate" | "if"
    ) {
        return Ok(None);
    }
    if opcode.is_empty() || args.is_empty() && !call.contains('(') {
        return Ok(None);
    }
    let (name, parameters) = expand_phase_gates(split_name_and_parameters(call)?);
    let qubits = resolve_qubits(args, registers)?;
    Ok(Some(QasmGate {
        name,
        qubits,
        parameters,
    }))
}

fn format_gate(gate: &QasmGate) -> String {
    let args = gate
        .qubits
        .iter()
        .map(|qubit| format!("{}[{}]", qubit.register, qubit.index))
        .collect::<Vec<_>>()
        .join(", ");
    if gate.parameters.is_empty() {
        format!("{} {};", gate.name, args)
    } else {
        let params = gate
            .parameters
            .iter()
            .map(|value| format_angle(*value))
            .collect::<Vec<_>>()
            .join(",");
        format!("{}({}) {};", gate.name, params, args)
    }
}

fn format_angle(value: f64) -> String {
    let mut text = format!("{value:.16}");
    if let Some(dot) = text.find('.') {
        while text.ends_with('0') && text.len() > dot + 2 {
            text.pop();
        }
    }
    text
}

fn strip_comment(line: &str) -> &str {
    line.split("//").next().unwrap_or(line)
}

fn split_call(statement: &str) -> (&str, &str) {
    let statement = statement.trim();
    if statement.find('(').is_some() {
        let mut depth = 0i32;
        for (offset, ch) in statement.char_indices() {
            match ch {
                '(' => depth += 1,
                ')' => {
                    depth -= 1;
                    if depth == 0 {
                        let end = offset + ch.len_utf8();
                        return (statement[..end].trim(), statement[end..].trim());
                    }
                }
                _ => {}
            }
        }
    }
    match statement.find(char::is_whitespace) {
        Some(pos) => (&statement[..pos], statement[pos + 1..].trim()),
        None => (statement, ""),
    }
}

fn split_name_and_parameters(call: &str) -> Result<(String, Vec<f64>), QasmError> {
    let call = call.trim();
    if let Some(open) = call.find('(') {
        if !call.ends_with(')') {
            return Err(QasmError::Angle(call.to_owned()));
        }
        let name = canonicalize_gate_name(&call[..open]);
        let inside = &call[open + 1..call.len() - 1];
        let mut parameters = Vec::new();
        if !inside.trim().is_empty() {
            for piece in inside.split(',') {
                parameters.push(parse_angle(piece.trim())?);
            }
        }
        return Ok((name, parameters));
    }
    Ok((canonicalize_gate_name(call), Vec::new()))
}

fn canonicalize_gate_name(raw: &str) -> String {
    let name = raw.trim().to_ascii_lowercase();
    if name == "cnot" {
        "cx".to_owned()
    } else {
        name
    }
}

/// `s` and `sdg` are virtual Z rotations. Only the parameterless form is rewritten.
fn expand_phase_gates(gate: (String, Vec<f64>)) -> (String, Vec<f64>) {
    let (name, parameters) = gate;
    if !parameters.is_empty() {
        return (name, parameters);
    }
    match name.as_str() {
        "s" => ("rz".to_owned(), vec![std::f64::consts::FRAC_PI_2]),
        "sdg" => ("rz".to_owned(), vec![-std::f64::consts::FRAC_PI_2]),
        _ => (name, parameters),
    }
}

fn parse_angle(raw: &str) -> Result<f64, QasmError> {
    let mut parser = AngleParser {
        bytes: raw.trim().as_bytes(),
        index: 0,
    };
    let value = parser
        .parse_expr()
        .map_err(|_| QasmError::Angle(raw.to_owned()))?;
    parser.skip_ws();
    if parser.index != parser.bytes.len() || !value.is_finite() {
        return Err(QasmError::Angle(raw.to_owned()));
    }
    Ok(value)
}

struct AngleParser<'a> {
    bytes: &'a [u8],
    index: usize,
}

impl<'a> AngleParser<'a> {
    fn parse_expr(&mut self) -> Result<f64, ()> {
        let mut value = self.parse_term()?;
        loop {
            self.skip_ws();
            match self.peek() {
                Some(b'+') => {
                    self.bump();
                    value += self.parse_term()?;
                }
                Some(b'-') => {
                    self.bump();
                    value -= self.parse_term()?;
                }
                _ => return Ok(value),
            }
        }
    }

    fn parse_term(&mut self) -> Result<f64, ()> {
        let mut value = self.parse_factor()?;
        loop {
            self.skip_ws();
            match self.peek() {
                Some(b'*') => {
                    self.bump();
                    value *= self.parse_factor()?;
                }
                Some(b'/') => {
                    self.bump();
                    let divisor = self.parse_factor()?;
                    if divisor == 0.0 {
                        return Err(());
                    }
                    value /= divisor;
                }
                _ => return Ok(value),
            }
        }
    }

    fn parse_factor(&mut self) -> Result<f64, ()> {
        self.skip_ws();
        if self.peek() == Some(b'-') {
            self.bump();
            return Ok(-self.parse_factor()?);
        }
        if self.peek() == Some(b'+') {
            self.bump();
            return self.parse_factor();
        }
        if self.peek() == Some(b'(') {
            self.bump();
            let value = self.parse_expr()?;
            self.skip_ws();
            if self.peek() != Some(b')') {
                return Err(());
            }
            self.bump();
            return Ok(value);
        }
        if self.starts_with_pi() {
            self.index += 2;
            return Ok(std::f64::consts::PI);
        }
        self.parse_number()
    }

    fn parse_number(&mut self) -> Result<f64, ()> {
        let start = self.index;
        while matches!(self.peek(), Some(b'0'..=b'9') | Some(b'.')) {
            self.bump();
        }
        if matches!(self.peek(), Some(b'e') | Some(b'E')) {
            let mark = self.index;
            self.bump();
            if matches!(self.peek(), Some(b'+') | Some(b'-')) {
                self.bump();
            }
            let digits = self.index;
            while matches!(self.peek(), Some(b'0'..=b'9')) {
                self.bump();
            }
            if self.index == digits {
                self.index = mark;
            }
        }
        if self.index == start {
            return Err(());
        }
        let text = std::str::from_utf8(&self.bytes[start..self.index]).map_err(|_| ())?;
        text.parse::<f64>().map_err(|_| ())
    }

    fn starts_with_pi(&self) -> bool {
        let end = self.index + 2;
        end <= self.bytes.len()
            && self.bytes[self.index].eq_ignore_ascii_case(&b'p')
            && self.bytes[self.index + 1].eq_ignore_ascii_case(&b'i')
            && !self
                .bytes
                .get(end)
                .copied()
                .is_some_and(|byte| byte.is_ascii_alphanumeric())
    }

    fn skip_ws(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t')) {
            self.bump();
        }
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.index).copied()
    }

    fn bump(&mut self) {
        self.index += 1;
    }
}

fn resolve_qubits(args: &str, registers: &[QuantumReg]) -> Result<Vec<QubitRef>, QasmError> {
    let mut qubits = Vec::new();
    for token in args.split(',') {
        let token = token.trim();
        if token.is_empty() {
            continue;
        }
        let endpoint = token.split("->").next().unwrap_or(token).trim();
        qubits.push(resolve_one(endpoint, registers)?);
    }
    if qubits.is_empty() {
        return Err(QasmError::Target(args.to_owned()));
    }
    Ok(qubits)
}

fn resolve_one(token: &str, registers: &[QuantumReg]) -> Result<QubitRef, QasmError> {
    let Some((name, index)) = split_index(token) else {
        return Err(QasmError::Target(token.to_owned()));
    };
    let global = if let Some(register) = registers.iter().find(|item| item.name == name) {
        if index >= register.length {
            return Err(QasmError::Target(token.to_owned()));
        }
        register.offset.saturating_add(index)
    } else if registers.is_empty() {
        index
    } else {
        return Err(QasmError::Target(format!("qasm register is not declared: {name}")));
    };
    Ok(QubitRef {
        register: name,
        index,
        global,
    })
}

fn split_index(token: &str) -> Option<(String, u32)> {
    let token = token.trim();
    let open = token.find('[')?;
    if !token.ends_with(']') {
        return None;
    }
    let name = token[..open].trim();
    if name.is_empty() {
        return None;
    }
    let index = token[open + 1..token.len() - 1]
        .trim()
        .parse::<u32>()
        .ok()?;
    Some((name.to_owned(), index))
}

#[cfg(test)]
mod tests {
    use super::{canonicalize_qasm, compact_idle_qasm, qasm_gates, QasmError};

    #[test]
    fn compound_pi_matches_the_decimal_literal() {
        let expr = qasm_gates("OPENQASM 2.0;\nqreg q[2];\nry(3*pi/4) q[1];\n").expect("expr");
        let lit =
            qasm_gates("OPENQASM 2.0;\nqreg q[2];\nry(2.356194490192345) q[1];\n").expect("lit");
        assert!((expr[0].parameters[0] - lit[0].parameters[0]).abs() < 1e-15);
        assert!((expr[0].parameters[0] - 2.356194490192345).abs() < 1e-14);
        assert_eq!(expr[0].qubits[0].index, 1);
        for sample in [
            "-3*pi/4",
            "(3*pi)/4",
            "2*pi/3",
            "0.5*pi",
            "1.5707963267948966e0",
        ] {
            let qasm = format!("OPENQASM 2.0;\nqreg q[1];\nry({sample}) q[0];\n");
            let parsed = qasm_gates(&qasm).unwrap_or_else(|_| panic!("{sample}"));
            assert!(parsed[0].parameters[0].is_finite(), "{sample}");
        }
        let rewritten = canonicalize_qasm("ry(3*pi/4) q[1];\n").expect("rewrite");
        let again = qasm_gates(&rewritten).expect("again");
        assert!((again[0].parameters[0] - expr[0].parameters[0]).abs() < 1e-15);
    }

    #[test]
    fn cnot_keeps_control_then_target() {
        let cnot = qasm_gates("OPENQASM 2.0;\nqreg q[2];\ncnot q[0], q[1];\n").expect("cnot");
        let cx = qasm_gates("OPENQASM 2.0;\nqreg q[2];\ncx q[0], q[1];\n").expect("cx");
        assert_eq!(cnot[0].name, "cx");
        assert_eq!(cx[0].name, "cx");
        assert_eq!(cnot[0].qubits[0].index, 0);
        assert_eq!(cnot[0].qubits[1].index, 1);
        assert_eq!(
            cnot[0].qubits.iter().map(|q| q.index).collect::<Vec<_>>(),
            cx[0].qubits.iter().map(|q| q.index).collect::<Vec<_>>()
        );
        let text = canonicalize_qasm("CNOT q[0], q[1];\n").expect("text");
        assert!(text.contains("cx q[0], q[1];"));
    }

    #[test]
    fn s_and_sdg_become_virtual_rz() {
        let s_gate = qasm_gates("OPENQASM 2.0;\nqreg q[2];\nS q[1];\n").expect("s");
        let rz = qasm_gates("OPENQASM 2.0;\nqreg q[2];\nrz(pi/2) q[1];\n").expect("rz");
        assert_eq!(s_gate[0].name, "rz");
        assert_eq!(s_gate[0].qubits[0].index, 1);
        assert!((s_gate[0].parameters[0] - rz[0].parameters[0]).abs() < 1e-15);
        assert!((s_gate[0].parameters[0] - std::f64::consts::FRAC_PI_2).abs() < 1e-15);
        let sdg = qasm_gates("sdg q[0];\n").expect("sdg");
        let minus = qasm_gates("rz(-pi/2) q[0];\n").expect("minus");
        assert_eq!(sdg[0].name, "rz");
        assert_eq!(sdg[0].qubits[0].index, 0);
        assert!((sdg[0].parameters[0] - minus[0].parameters[0]).abs() < 1e-15);
        assert!((sdg[0].parameters[0] + std::f64::consts::FRAC_PI_2).abs() < 1e-15);
        let text = canonicalize_qasm("s q[0];\nsdg q[1];\n").expect("text");
        assert!(text.contains("rz("));
        assert!(!text.contains("sdg"));
        assert!(!text.lines().any(|line| line.starts_with("s ")));
        let again = canonicalize_qasm(&text).expect("again");
        assert_eq!(again, text);
        let sx = qasm_gates("sx q[0];\n").expect("sx");
        assert_eq!(sx[0].name, "sx");
        assert!(sx[0].parameters.is_empty());
    }

    #[test]
    fn angle_errors_stay_distinct_from_target_errors() {
        let angle = qasm_gates("OPENQASM 2.0;\nqreg q[1];\nry(3*pi/) q[0];\n").expect_err("angle");
        assert!(matches!(angle, QasmError::Angle(_)));
        assert!(angle.to_string().contains("malformed angle expression"));
        assert!(!angle.to_string().contains("malformed target qubit"));
        let qubit = qasm_gates("OPENQASM 2.0;\nqreg q[1];\nry(pi/2) q[9];\n").expect_err("qubit");
        assert!(matches!(qubit, QasmError::Target(_)));
        assert!(qubit.to_string().contains("malformed target qubit"));
        assert!(!qubit.to_string().contains("malformed angle expression"));
    }

    #[test]
    fn openqasm3_braket_program_normalizes_to_openqasm2() {
        let source = "\
OPENQASM 3.0;
include \"stdgates.inc\";
qubit[2] q;
bit[2] c;
h q[0];
cnot q[0], q[1];
ry(3*pi/4) q[1];
c = measure q;
";
        let text = canonicalize_qasm(source).expect("oq3");
        assert!(text.starts_with("OPENQASM 2.0;\ninclude \"qelib1.inc\";\n"));
        assert!(text.contains("qreg q[2];"));
        assert!(text.contains("creg c[2];"));
        assert!(!text.contains("qubit["));
        assert!(!text.contains("bit["));
        assert!(!text.to_ascii_lowercase().contains("cnot"));
        assert!(text.contains("cx q[0], q[1];"));
        assert!(text.contains("measure q[0] -> c[0];"));
        assert!(text.contains("measure q[1] -> c[1];"));
        assert!(!text.contains("measure q -> c;"));
        assert!(!text.contains("stdgates"));
        assert!(!text.contains("OPENQASM 3"));
        assert_eq!(canonicalize_qasm(&text).expect("again"), text);
        let gates = qasm_gates(source).expect("gates");
        assert_eq!(gates[0].name, "h");
        assert_eq!(gates[1].name, "cx");
        assert_eq!(
            gates[1].qubits.iter().map(|q| q.index).collect::<Vec<_>>(),
            vec![0, 1]
        );
        assert_eq!(gates[2].name, "ry");
        assert!((gates[2].parameters[0] - 2.356194490192345).abs() < 1e-14);
        let literal =
            qasm_gates("OPENQASM 2.0;\nqreg q[2];\nry(2.356194490192345) q[1];\n").expect("lit");
        assert!((gates[2].parameters[0] - literal[0].parameters[0]).abs() < 1e-14);
    }

    #[test]
    fn openqasm3_register_and_measure_forms() {
        let text =
            canonicalize_qasm("OPENQASM 3;\nqubit q;\nbit c;\nc[0] = measure q[0];\nmeasure q;\n")
                .expect("forms");
        assert!(text.contains("OPENQASM 2.0;"));
        assert!(text.contains("include \"qelib1.inc\";"));
        assert!(text.contains("qreg q[1];"));
        assert!(text.contains("creg c[1];"));
        assert!(text.contains("measure q[0] -> c[0];"));
        assert!(text.contains("measure q;"));
        let indexed = canonicalize_qasm(
            "OPENQASM 2.0;\nqreg q[2];\ncreg c[2];\nc[1] = measure q[1];\nmeasure q[0];\n",
        )
        .expect("indexed");
        assert!(indexed.contains("measure q[1] -> c[1];"));
        assert!(indexed.contains("measure q[0];"));
        assert!(!indexed.contains("include "));
        let decl = canonicalize_qasm("qubit[2] q;\n").expect("decl");
        assert!(decl.starts_with("qreg q[2];"));
        let range = qasm_gates("OPENQASM 3.0;\nqubit[2] q;\nry(pi/2) q[9];\n").expect_err("range");
        assert!(range.to_string().contains("malformed target qubit 'q[9]'"));
        assert!(!range.to_string().contains("malformed angle expression"));
    }

    #[test]
    fn heron_register_compacts_to_the_active_wires() {
        let wires = [3_u32, 14, 15, 29, 30, 48, 49, 71, 90, 112];
        let mut wide = String::from("OPENQASM 2.0;\nqreg q[156];\ncreg c[10];\n");
        wide.push_str("rz(0.5) q[3];\nsx q[14];\nx q[15];\n");
        wide.push_str("cz q[3], q[14];\necr q[14], q[15];\nid q[112];\n");
        wide.push_str("delay(20) q[0];\nbarrier q[1], q[2];\n");
        for (slot, wire) in wires.iter().enumerate() {
            wide.push_str(&format!("measure q[{wire}] -> c[{slot}];\n"));
        }
        let mut dense = String::from("OPENQASM 2.0;\nqreg q[10];\ncreg c[10];\n");
        dense.push_str("rz(0.5) q[0];\nsx q[1];\nx q[2];\n");
        dense.push_str("cz q[0], q[1];\necr q[1], q[2];\nid q[9];\n");
        for slot in 0..wires.len() {
            dense.push_str(&format!("measure q[{slot}] -> c[{slot}];\n"));
        }
        let compacted = compact_idle_qasm(&wide).expect("wide");
        assert_eq!(compacted.physical_qubits, wires);
        assert!(compacted.qasm.contains("qreg q[10];"));
        assert!(compacted.qasm.contains("creg c[10];"));
        assert!(compacted.qasm.contains("measure q[9] -> c[9];"));
        assert!(!compacted.qasm.contains("q[112]"));
        assert!(!compacted.qasm.contains("delay"));
        assert!(!compacted.qasm.contains("barrier"));
        let left = qasm_gates(&compacted.qasm).expect("left");
        let right = qasm_gates(&dense).expect("right");
        assert_eq!(left, right);
        let again = compact_idle_qasm(&compacted.qasm).expect("again");
        assert_eq!(again.physical_qubits, (0..10).collect::<Vec<_>>());
        assert_eq!(again.qasm, compacted.qasm);
    }

    #[test]
    fn heron_last_wire_compacts_to_the_final_active_index() {
        let wires = [3_u32, 14, 15, 29, 30, 48, 49, 71, 90, 155];
        let mut wide = String::from("OPENQASM 2.0;\nqreg q[156];\ncreg c[10];\n");
        wide.push_str("rz(0.5) q[3];\necr q[14], q[15];\nid q[155];\n");
        for (slot, wire) in wires.iter().enumerate() {
            wide.push_str(&format!("measure q[{wire}] -> c[{slot}];\n"));
        }
        let compacted = compact_idle_qasm(&wide).expect("q[155]");
        assert_eq!(compacted.physical_qubits, wires);
        assert!(compacted.qasm.contains("qreg q[10];"));
        assert!(compacted.qasm.contains("measure q[9] -> c[9];"));
        assert!(!compacted.qasm.contains("q[155]"));

        let falcon = "OPENQASM 2.0;\nqreg q[27];\ncreg c[5];\nsx q[1];\nsx q[4];\nsx q[9];\nsx q[16];\nsx q[26];\nmeasure q[1] -> c[0];\nmeasure q[4] -> c[1];\nmeasure q[9] -> c[2];\nmeasure q[16] -> c[3];\nmeasure q[26] -> c[4];\n";
        let small = compact_idle_qasm(falcon).expect("falcon");
        assert_eq!(small.physical_qubits, vec![1, 4, 9, 16, 26]);
        assert!(small.qasm.contains("qreg q[5];"));
        assert!(small.qasm.contains("measure q[4] -> c[4];"));
    }

    #[test]
    fn broadcast_measure_keeps_an_ungated_wire() {
        let source = "\
OPENQASM 2.0;
qreg q[3];
creg c[3];
x q[0];
ry(0.7) q[1];
measure q -> c;
";
        let compacted = compact_idle_qasm(source).expect("broadcast");
        assert_eq!(compacted.physical_qubits, vec![0, 1, 2]);
        assert!(compacted.qasm.contains("measure q[2] -> c[2];"));
        let again = canonicalize_qasm(&compacted.qasm).expect("again");
        assert_eq!(again, compacted.qasm);
        let mismatch = compact_idle_qasm("OPENQASM 2.0;\nqreg q[3];\ncreg c[2];\nmeasure q -> c;\n");
        assert!(mismatch
            .expect_err("widths")
            .to_string()
            .contains("widths differ"));
        let missing = compact_idle_qasm("OPENQASM 2.0;\nqreg q[2];\nmeasure q -> c;\n");
        assert!(missing
            .expect_err("undeclared")
            .to_string()
            .contains("not declared"));
        let conditional = canonicalize_qasm(
            "OPENQASM 2.0;\nqreg q[2];\ncreg c[2];\nif(c==1) measure q -> c;\n",
        )
        .expect("if");
        assert!(conditional.contains("measure q[0] -> c[0];"));
        assert!(conditional.contains("measure q[1] -> c[1];"));
        assert!(!conditional.to_ascii_lowercase().contains("if("));
    }

    #[test]
    fn gate_body_formal_arguments_are_not_circuit_wires() {
        let single = "\
OPENQASM 2.0;
qreg q[1];
gate r(param0,param1) q0 { u(param0,-(pi/2) + param1,(pi/2) - param1) q0; }
r(0.2, 0.4) q[0];
";
        let multi = "\
OPENQASM 2.0;
qreg q[1];
gate r(param0,param1) q0 {
u(param0,-(pi/2) + param1,(pi/2) - param1) q0;
}
r(0.2, 0.4) q[0];
";
        for source in [single, multi] {
            let gates = qasm_gates(source).expect("gates");
            assert_eq!(gates.len(), 1);
            assert_eq!(gates[0].name, "r");
            assert_eq!(gates[0].qubits[0].index, 0);
            assert_eq!(gates[0].parameters.len(), 2);
            let text = canonicalize_qasm(source).expect("text");
            assert!(text.contains("q0"));
            assert!(!text.contains("q0["));
            let compacted = compact_idle_qasm(source).expect("compact");
            assert_eq!(compacted.physical_qubits, vec![0]);
        }
        let prx = qasm_gates("OPENQASM 2.0;\nqreg q[1];\nprx(0.1, 0.2) q[0];\n").expect("prx");
        assert_eq!(prx[0].name, "prx");
        assert_eq!(prx[0].parameters.len(), 2);
        assert_eq!(prx[0].qubits.len(), 1);
    }

    #[test]
    fn named_and_split_registers_keep_flat_global_indices() {
        let node = "\
OPENQASM 2.0;
qreg node[8];
creg ro[8];
h node[3];
cx node[1], node[5];
measure node[3] -> ro[3];
";
        let gates = qasm_gates(node).expect("node");
        assert_eq!(gates[0].qubits[0].global, 3);
        assert_eq!(gates[1].qubits[0].global, 1);
        assert_eq!(gates[1].qubits[1].global, 5);
        let text = canonicalize_qasm(node).expect("node text");
        assert!(text.contains("h node[3];"));
        assert!(text.contains("cx node[1], node[5];"));
        assert!(text.contains("measure node[3] -> ro[3];"));

        let split = "\
OPENQASM 2.0;
qreg a[4];
qreg b[4];
creg ca[4];
creg cb[4];
cx a[3], b[0];
measure a[3] -> ca[3];
measure b[0] -> cb[0];
";
        let gates = qasm_gates(split).expect("split");
        assert_eq!(gates[0].name, "cx");
        assert_eq!(gates[0].qubits[0].global, 3);
        assert_eq!(gates[0].qubits[1].index, 0);
        assert_eq!(gates[0].qubits[1].global, 4);
        let text = canonicalize_qasm(split).expect("split text");
        assert!(text.contains("cx a[3], b[0];"));
        assert!(text.contains("measure b[0] -> cb[0];"));
    }
}
