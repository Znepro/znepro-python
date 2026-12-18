//! IQM quality-metric-set calibration extractor.
//!
//! IQM observations carry SI seconds unless `unit` says otherwise. This module
//! converts them with the same helpers as the Qiskit extractor:
//! coherence lands in microseconds (`t1_us` / `t2_us`) and gate durations land
//! in nanoseconds (`gate_time_1q_ns` / `gate_time_2q_ns`). Readout duration is
//! recognized and then dropped: `HardwareCalibration` has no readout-duration
//! field, and the Qiskit extractor skips `measure` the same way.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::Value;

use crate::adapters::{apply_layout, to_ns, to_us};
use crate::layout::QubitLayout;
use crate::schema::{
    sanitize_error, sanitize_positive, sanitize_readout, ClientError, EdgeCalibration,
    HardwareCalibration, QubitCalibration,
};

const RANK_NONE: u8 = 255;

#[derive(Clone, Copy)]
struct Ranked {
    rank: u8,
    value: f64,
}

impl Ranked {
    fn accept(&mut self, rank: u8, value: f64) {
        if rank < self.rank {
            self.rank = rank;
            self.value = value;
        }
    }

    fn get(self) -> Option<f64> {
        if self.rank == RANK_NONE {
            None
        } else {
            Some(self.value)
        }
    }
}

impl Default for Ranked {
    fn default() -> Self {
        Self {
            rank: RANK_NONE,
            value: 0.0,
        }
    }
}

struct QubitDraft {
    t1: Option<f64>,
    t2: Ranked,
    error_1q: Ranked,
    gate_1q_ns: Option<f64>,
    p01: Ranked,
    p10: Ranked,
}

impl Default for QubitDraft {
    fn default() -> Self {
        Self {
            t1: None,
            t2: Ranked::default(),
            error_1q: Ranked::default(),
            gate_1q_ns: None,
            p01: Ranked::default(),
            p10: Ranked::default(),
        }
    }
}

struct EdgeDraft {
    error_2q: Ranked,
    gate_2q_ns: Option<f64>,
}

impl Default for EdgeDraft {
    fn default() -> Self {
        Self {
            error_2q: Ranked::default(),
            gate_2q_ns: None,
        }
    }
}

struct Observation {
    dut: String,
    value: f64,
    unit: Option<String>,
}

/// Extract a calibration card from an IQM quality-metric-set document.
pub fn extract_from_iqm_json(
    raw: &Value,
    layout: Option<&QubitLayout>,
) -> Result<HardwareCalibration, ClientError> {
    let raw = crate::adapters::unwrap_calibration_snapshot(raw);
    let names = name_map(raw);
    let observations = collect_observations(raw);
    let mut qubits: BTreeMap<u32, QubitDraft> = BTreeMap::new();
    let mut edges: BTreeMap<(u32, u32), EdgeDraft> = BTreeMap::new();
    for observation in &observations {
        absorb(observation, &names, &mut qubits, &mut edges);
    }
    let calib = finish(qubits, edges);
    if let Some(layout) = layout {
        validate_layout(&calib, layout)?;
    }
    apply_layout(calib, layout)
}

fn finish(
    drafts: BTreeMap<u32, QubitDraft>,
    edges: BTreeMap<(u32, u32), EdgeDraft>,
) -> HardwareCalibration {
    let mut qubits = BTreeMap::new();
    for (index, draft) in drafts {
        let row = QubitCalibration {
            t1_us: sanitize_positive(draft.t1),
            t2_us: sanitize_positive(draft.t2.get()),
            error_1q: draft.error_1q.get().and_then(|value| sanitize_error(Some(value))),
            gate_time_1q_ns: sanitize_positive(draft.gate_1q_ns),
            prob_meas1_prep0: draft.p01.get().and_then(|value| sanitize_readout(Some(value))),
            prob_meas0_prep1: draft.p10.get().and_then(|value| sanitize_readout(Some(value))),
        };
        if !row.is_empty() {
            qubits.insert(index, row);
        }
    }
    let mut edge_rows = Vec::new();
    for ((q0, q1), draft) in edges {
        edge_rows.push(EdgeCalibration {
            q0,
            q1,
            error_2q: draft
                .error_2q
                .get()
                .and_then(|value| sanitize_error(Some(value)))
                .unwrap_or(0.0),
            gate_time_2q_ns: sanitize_positive(draft.gate_2q_ns),
        });
    }
    HardwareCalibration {
        default_error_1q: None,
        default_error_2q: None,
        default_gate_time_1q_ns: None,
        default_gate_time_2q_ns: None,
        qubits,
        edges: edge_rows,
        applied_layout: None,
    }
}

fn validate_layout(calib: &HardwareCalibration, layout: &QubitLayout) -> Result<(), ClientError> {
    let mut used = Vec::new();
    match layout {
        QubitLayout::LogicalToPhysical(list) => {
            if list.is_empty() {
                return Err(ClientError::msg("layout is empty"));
            }
            let mut seen = BTreeSet::new();
            for &qubit in list {
                if !seen.insert(qubit) {
                    return Err(ClientError::msg(
                        "layout contains a duplicate physical qubit index",
                    ));
                }
                used.push(qubit);
            }
        }
        QubitLayout::PhysicalToLogical(map) => {
            if map.is_empty() {
                return Err(ClientError::msg("layout is empty"));
            }
            used.extend(map.keys().copied());
        }
    }
    let mut known = BTreeSet::new();
    known.extend(calib.qubits.keys().copied());
    for edge in &calib.edges {
        known.insert(edge.q0);
        known.insert(edge.q1);
    }
    for qubit in used {
        if !known.contains(&qubit) {
            return Err(ClientError::msg(format!(
                "layout physical qubit {qubit} is outside the calibrated device"
            )));
        }
    }
    Ok(())
}

fn name_map(raw: &Value) -> BTreeMap<String, u32> {
    let mut names = BTreeMap::new();
    if let Some(node) = raw.get("qubit_names") {
        absorb_names(&mut names, node);
    }
    if let Some(set) = raw.get("quality_metric_set") {
        if let Some(node) = set.get("qubit_names") {
            absorb_names(&mut names, node);
        }
    }
    names
}

fn absorb_names(names: &mut BTreeMap<String, u32>, node: &Value) {
    let Some(obj) = node.as_object() else {
        return;
    };
    for (key, value) in obj {
        if let Some(label) = value.as_str() {
            if let Ok(index) = key.parse::<u32>() {
                remember(names, label, index);
                continue;
            }
        }
        if let Some(index) = json_index(value) {
            remember(names, key, index);
        }
    }
}

fn remember(names: &mut BTreeMap<String, u32>, label: &str, index: u32) {
    names.insert(label.to_string(), index);
    if let Some(canonical) = canonical_qb(label) {
        names.insert(canonical, index);
    }
}

fn json_index(value: &Value) -> Option<u32> {
    if let Some(index) = value.as_u64() {
        return u32::try_from(index).ok();
    }
    if let Some(index) = value.as_i64() {
        if index >= 0 {
            return u32::try_from(index).ok();
        }
    }
    value.as_str().and_then(|text| text.parse::<u32>().ok())
}

fn collect_observations(raw: &Value) -> Vec<Observation> {
    let mut out = Vec::new();
    let metric = raw.get("quality_metric_set").unwrap_or(raw);
    push_container(&mut out, metric);
    if let Some(durations) = raw.get("gate_durations") {
        push_container(&mut out, durations);
    }
    out
}

fn push_container(out: &mut Vec<Observation>, node: &Value) {
    if let Some(rows) = node.as_array() {
        for row in rows {
            push_observation(out, row, None);
        }
        return;
    }
    let Some(obj) = node.as_object() else {
        return;
    };
    if let Some(rows) = obj.get("observations").and_then(Value::as_array) {
        for row in rows {
            push_observation(out, row, None);
        }
        return;
    }
    for (key, value) in obj {
        if key.contains('.') {
            push_observation(out, value, Some(key));
        }
    }
}

fn push_observation(out: &mut Vec<Observation>, node: &Value, dut_override: Option<&str>) {
    if let Some(number) = node.as_f64() {
        if let Some(dut) = dut_override {
            out.push(Observation {
                dut: dut.to_string(),
                value: number,
                unit: None,
            });
        }
        return;
    }
    let Some(obj) = node.as_object() else {
        return;
    };
    if obj.get("invalid").and_then(Value::as_bool) == Some(true) {
        return;
    }
    let dut = dut_override
        .map(str::to_string)
        .or_else(|| obj.get("dut_field").and_then(Value::as_str).map(str::to_string));
    let Some(dut) = dut else {
        return;
    };
    let Some(value) = obj.get("value").and_then(Value::as_f64) else {
        return;
    };
    if !value.is_finite() {
        return;
    }
    let unit = obj
        .get("unit")
        .and_then(Value::as_str)
        .map(str::to_string);
    out.push(Observation { dut, value, unit });
}

fn absorb(
    observation: &Observation,
    names: &BTreeMap<String, u32>,
    qubits: &mut BTreeMap<u32, QubitDraft>,
    edges: &mut BTreeMap<(u32, u32), EdgeDraft>,
) {
    let (path, herald) = split_dut(&observation.dut);
    let labels = qb_labels(path);
    if labels.is_empty() {
        return;
    }
    let lower = path.to_ascii_lowercase();
    if labels.len() >= 2 || path.contains("__") {
        let Some(pair) = labels.get(0).zip(labels.get(1)) else {
            return;
        };
        let Some(left) = resolve_qb(*pair.0, names) else {
            return;
        };
        let Some(right) = resolve_qb(*pair.1, names) else {
            return;
        };
        let Some(key) = canonical_pair(left, right) else {
            return;
        };
        absorb_edge(&lower, observation, key, edges);
        return;
    }
    let Some(index) = resolve_qb(labels[0], names) else {
        return;
    };
    absorb_qubit(&lower, herald, observation, index, qubits);
}

fn absorb_qubit(
    path: &str,
    herald: bool,
    observation: &Observation,
    index: u32,
    qubits: &mut BTreeMap<u32, QubitDraft>,
) {
    let draft = qubits.entry(index).or_default();
    if path.starts_with("characterization.model.") && path.ends_with(".t1_time") {
        if draft.t1.is_none() {
            draft.t1 = coherence_us(observation.value, observation.unit.as_deref());
        }
        return;
    }
    if path.starts_with("characterization.model.") && path.ends_with(".t2_time") {
        if let Some(value) = coherence_us(observation.value, observation.unit.as_deref()) {
            draft.t2.accept(0, value);
        }
        return;
    }
    if path.starts_with("characterization.model.") && path.ends_with(".t2_echo_time") {
        if let Some(value) = coherence_us(observation.value, observation.unit.as_deref()) {
            draft.t2.accept(1, value);
        }
        return;
    }
    if path.starts_with("metrics.ssro.") && path.ends_with(".error_0_to_1") {
        if let Some(value) = probability(observation.value) {
            draft.p01.accept(if herald { 1 } else { 0 }, value);
        }
        return;
    }
    if path.starts_with("metrics.ssro.") && path.ends_with(".error_1_to_0") {
        if let Some(value) = probability(observation.value) {
            draft.p10.accept(if herald { 1 } else { 0 }, value);
        }
        return;
    }
    if path.starts_with("metrics.ssro.")
        && (path.contains("measure_fidelity") || path.ends_with(".fidelity"))
    {
        if let Some(value) = fidelity_error(observation.value) {
            draft.p01.accept(2, value);
            draft.p10.accept(2, value);
        }
        return;
    }
    if path.starts_with("metrics.ssro.") && path.contains("assignment_error") {
        if let Some(value) = probability(observation.value) {
            draft.p01.accept(3, value);
            draft.p10.accept(3, value);
        }
        return;
    }
    if let Some(rank) = one_qubit_fidelity_rank(path) {
        if let Some(value) = fidelity_error(observation.value) {
            draft.error_1q.accept(rank, value);
        }
        return;
    }
    if path.starts_with("gates.prx.") && path.ends_with(".duration") {
        if draft.gate_1q_ns.is_none() {
            draft.gate_1q_ns = duration_ns(observation.value, observation.unit.as_deref());
        }
    }
}

fn absorb_edge(
    path: &str,
    observation: &Observation,
    key: (u32, u32),
    edges: &mut BTreeMap<(u32, u32), EdgeDraft>,
) {
    let draft = edges.entry(key).or_default();
    if let Some(rank) = two_qubit_fidelity_rank(path) {
        if let Some(value) = fidelity_error(observation.value) {
            draft.error_2q.accept(rank, value);
        }
        return;
    }
    if path.starts_with("gates.cz.") && path.ends_with(".duration") && draft.gate_2q_ns.is_none() {
        draft.gate_2q_ns = duration_ns(observation.value, observation.unit.as_deref());
    }
}

fn one_qubit_fidelity_rank(path: &str) -> Option<u8> {
    if !path.contains(".fidelity") || path.contains("__") {
        return None;
    }
    if path.contains("metrics.rb.prx.drag_crf_sx.") {
        return Some(0);
    }
    if path.starts_with("metrics.rb.prx.") {
        return Some(1);
    }
    if path.contains("metrics.rb.clifford.xy_sx.") {
        return Some(2);
    }
    if path.starts_with("metrics.rb.clifford.xy") {
        return Some(3);
    }
    None
}

fn two_qubit_fidelity_rank(path: &str) -> Option<u8> {
    if !path.contains(".fidelity") {
        return None;
    }
    if path.contains("metrics.irb.cz.slepian_crf.") {
        return Some(0);
    }
    if path.starts_with("metrics.irb.cz.") {
        return Some(1);
    }
    if path.starts_with("metrics.rb.clifford.uz_cz.") {
        return Some(2);
    }
    None
}

fn split_dut(dut: &str) -> (&str, bool) {
    let herald = dut.to_ascii_lowercase().contains("herald");
    let path = dut.split(':').next().unwrap_or(dut).trim();
    (path, herald)
}

fn qb_labels(path: &str) -> Vec<u32> {
    let bytes = path.as_bytes();
    let mut found = Vec::new();
    let mut index = 0;
    while index + 2 < bytes.len() {
        let marker = bytes[index].eq_ignore_ascii_case(&b'Q')
            && bytes[index + 1].eq_ignore_ascii_case(&b'B');
        if marker {
            let start = index + 2;
            let mut cursor = start;
            while cursor < bytes.len() && bytes[cursor].is_ascii_digit() {
                cursor += 1;
            }
            if cursor > start {
                if let Ok(number) = path[start..cursor].parse::<u32>() {
                    found.push(number);
                }
                index = cursor;
                continue;
            }
        }
        index += 1;
    }
    found
}

fn canonical_qb(label: &str) -> Option<String> {
    let lower = label.to_ascii_lowercase();
    let rest = lower.strip_prefix("qb")?;
    if rest.is_empty() || !rest.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    Some(format!("QB{rest}"))
}

fn resolve_qb(number: u32, names: &BTreeMap<String, u32>) -> Option<u32> {
    let canonical = format!("QB{number}");
    if let Some(index) = names.get(&canonical) {
        return Some(*index);
    }
    if number == 0 {
        return None;
    }
    Some(number - 1)
}

fn canonical_pair(left: u32, right: u32) -> Option<(u32, u32)> {
    if left == right {
        None
    } else if left < right {
        Some((left, right))
    } else {
        Some((right, left))
    }
}

/// IQM omits `unit` to mean seconds. Qiskit's `to_us` treats a missing unit as
/// microseconds, so the missing unit is filled in before that conversion.
fn coherence_unit(unit: Option<&str>) -> &'static str {
    match unit.map(str::trim).filter(|text| !text.is_empty()) {
        None => "s",
        Some(text) => canonical_time_unit(text),
    }
}

fn canonical_time_unit(unit: &str) -> &'static str {
    match unit.trim().to_ascii_lowercase().as_str() {
        "s" | "sec" => "s",
        "ms" => "ms",
        "us" | "µs" | "μs" => "us",
        "ns" => "ns",
        _ => "s",
    }
}

fn coherence_us(value: f64, unit: Option<&str>) -> Option<f64> {
    to_us(value, Some(coherence_unit(unit)))
}

fn duration_ns(value: f64, unit: Option<&str>) -> Option<f64> {
    to_ns(value, Some(coherence_unit(unit)))
}

fn probability(value: f64) -> Option<f64> {
    if value.is_finite() {
        Some(value.clamp(0.0, 1.0))
    } else {
        None
    }
}

fn fidelity_error(fidelity: f64) -> Option<f64> {
    probability(fidelity).map(|value| 1.0 - value)
}

#[cfg(test)]
mod tests {
    use super::extract_from_iqm_json;
    use crate::layout::QubitLayout;

    #[test]
    fn seconds_and_subunits_share_qiskit_card_units() {
        let seconds = serde_json::json!({
            "format": "iqm_quality_metric_set",
            "quality_metric_set": {
                "observations": [
                    {"dut_field": "characterization.model.QB1.t1_time", "value": 35e-6, "unit": "s"},
                    {"dut_field": "characterization.model.QB1.t2_time", "value": 28e-6, "unit": "s"},
                    {"dut_field": "gates.prx.drag_crf_sx.QB1.duration", "value": 40e-9, "unit": "s"},
                    {"dut_field": "gates.cz.slepian_crf.QB1__QB2.duration", "value": 120e-9, "unit": "s"}
                ]
            }
        });
        let mixed = serde_json::json!({
            "observations": [
                {"dut_field": "characterization.model.QB1.t1_time", "value": 35.0, "unit": "us"},
                {"dut_field": "characterization.model.QB1.t2_time", "value": 28000.0, "unit": "ns"},
                {"dut_field": "gates.prx.drag_crf_sx.QB1.duration", "value": 40.0, "unit": "ns"},
                {"dut_field": "gates.cz.slepian_crf.QB1__QB2.duration", "value": 0.12, "unit": "us"}
            ]
        });
        let left = extract_from_iqm_json(&seconds, None).expect("seconds");
        let right = extract_from_iqm_json(&mixed, None).expect("mixed");
        let q0 = left.qubits.get(&0).expect("q0");
        assert!((q0.t1_us.unwrap() - 35.0).abs() < 1e-9);
        assert!((q0.t2_us.unwrap() - 28.0).abs() < 1e-6);
        assert!((q0.gate_time_1q_ns.unwrap() - 40.0).abs() < 1e-6);
        assert!((left.edges[0].gate_time_2q_ns.unwrap() - 120.0).abs() < 1e-6);
        assert!((left.qubits[&0].t1_us.unwrap() - right.qubits[&0].t1_us.unwrap()).abs() < 1e-9);
        assert!((left.qubits[&0].t2_us.unwrap() - right.qubits[&0].t2_us.unwrap()).abs() < 1e-6);
        assert!((left.qubits[&0].gate_time_1q_ns.unwrap() - right.qubits[&0].gate_time_1q_ns.unwrap()).abs() < 1e-6);
        assert!((left.edges[0].gate_time_2q_ns.unwrap() - right.edges[0].gate_time_2q_ns.unwrap()).abs() < 1e-6);
    }

    #[test]
    fn layout_swap_and_out_of_range() {
        let raw = serde_json::json!({
            "observations": [
                {"dut_field": "characterization.model.QB1.t1_time", "value": 10e-6, "unit": "s"},
                {"dut_field": "characterization.model.QB2.t1_time", "value": 20e-6, "unit": "s"}
            ]
        });
        let swapped = extract_from_iqm_json(
            &raw,
            Some(&QubitLayout::LogicalToPhysical(vec![1, 0])),
        )
        .expect("swap");
        assert!((swapped.qubits[&0].t1_us.unwrap() - 20.0).abs() < 1e-9);
        assert!((swapped.qubits[&1].t1_us.unwrap() - 10.0).abs() < 1e-9);
        let missing = extract_from_iqm_json(&raw, Some(&QubitLayout::LogicalToPhysical(vec![4])));
        assert!(missing
            .expect_err("range")
            .to_string()
            .contains("outside the calibrated device"));
    }
}
