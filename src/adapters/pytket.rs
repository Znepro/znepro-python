//! Quantinuum / Pytket BackendInfo calibration extractor.

use std::collections::BTreeMap;

use serde_json::Value;

use crate::adapters::{apply_layout, parse_valued, to_ns, to_us};
use crate::layout::QubitLayout;
use crate::schema::{
    sanitize_error, sanitize_positive, sanitize_readout, ClientError, EdgeCalibration,
    HardwareCalibration, QubitCalibration,
};

const DEFAULT_1Q_NS: f64 = 25_000.0;
const DEFAULT_2Q_NS: f64 = 250_000.0;

fn node_index(nodes: &[Value], key: &str) -> Option<u32> {
    if let Ok(i) = key.parse::<u32>() {
        return Some(i);
    }
    for (idx, node) in nodes.iter().enumerate() {
        if node.as_str() == Some(key) {
            return Some(idx as u32);
        }
        if let Some(obj) = node.as_object() {
            if obj.get("id").and_then(|v| v.as_str()) == Some(key)
                || obj.get("name").and_then(|v| v.as_str()) == Some(key)
            {
                return Some(idx as u32);
            }
        }
    }
    // "q0" / "Q0" are qubit indices even when the node table uses another label.
    let stripped = key
        .strip_prefix('q')
        .or_else(|| key.strip_prefix('Q'))
        .unwrap_or(key);
    if stripped != key {
        if let Ok(index) = stripped.parse::<u32>() {
            return Some(index);
        }
    }
    None
}

fn parse_edge_key(key: &str, nodes: &[Value]) -> Option<(u32, u32)> {
    let cleaned = key
        .trim()
        .trim_matches(|c| c == '(' || c == ')' || c == '[' || c == ']')
        .replace(' ', "");
    let parts: Vec<&str> = if cleaned.contains(',') {
        cleaned.split(',').collect()
    } else if cleaned.contains('_') {
        cleaned.split('_').collect()
    } else if cleaned.contains('-') {
        cleaned.split('-').collect()
    } else {
        return None;
    };
    if parts.len() != 2 {
        return None;
    }
    Some((node_index(nodes, parts[0])?, node_index(nodes, parts[1])?))
}

/// Extract normalized calibration from a serialized Pytket `BackendInfo` dump.
pub fn extract_from_pytket_json(
    raw: &Value,
    layout: Option<&QubitLayout>,
) -> Result<HardwareCalibration, ClientError> {
    let nodes = raw
        .get("nodes")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let n = if nodes.is_empty() {
        raw.get("n_nodes").and_then(|v| v.as_u64()).unwrap_or(0) as usize
    } else {
        nodes.len()
    };

    let mut qubits: BTreeMap<u32, QubitCalibration> = BTreeMap::new();
    for q in 0..n as u32 {
        qubits.insert(q, QubitCalibration::default());
    }

    if let Some(obj) = raw
        .get("averaged_node_gate_errors")
        .and_then(|v| v.as_object())
    {
        for (key, val) in obj {
            let Some(q) = node_index(&nodes, key).or_else(|| key.parse::<u32>().ok()) else {
                continue;
            };
            let err = val.as_f64().and_then(|v| sanitize_error(Some(v)));
            qubits.entry(q).or_default().error_1q = err;
        }
    }

    let mut edges = Vec::new();
    if let Some(obj) = raw
        .get("averaged_edge_gate_errors")
        .and_then(|v| v.as_object())
    {
        for (key, val) in obj {
            let Some((q0, q1)) = parse_edge_key(key, &nodes) else {
                continue;
            };
            let err = val
                .as_f64()
                .and_then(|v| sanitize_error(Some(v)))
                .unwrap_or(0.0);
            edges.push(EdgeCalibration {
                q0,
                q1,
                error_2q: err,
                gate_time_2q_ns: None,
            });
        }
    }

    if let Some(arr) = raw.get("all_readout_errors").and_then(|v| v.as_array()) {
        for (idx, entry) in arr.iter().enumerate() {
            let q = idx as u32;
            let slot = qubits.entry(q).or_default();
            if let Some(mat) = entry.as_array() {
                // [[p00, p10], [p01, p11]]
                if mat.len() >= 2 {
                    let row0 = mat[0].as_array();
                    let row1 = mat[1].as_array();
                    if let (Some(r0), Some(r1)) = (row0, row1) {
                        if r0.len() >= 2 {
                            slot.prob_meas1_prep0 = sanitize_readout(r0[1].as_f64());
                        }
                        if r1.len() >= 1 {
                            slot.prob_meas0_prep1 = sanitize_readout(r1[0].as_f64());
                        }
                        continue;
                    }
                }
            }
            if let Some(e) = entry.as_f64().and_then(|v| sanitize_readout(Some(v))) {
                slot.prob_meas1_prep0 = Some(e);
                slot.prob_meas0_prep1 = Some(e);
            }
        }
    } else if let Some(obj) = raw.get("all_readout_errors").and_then(|v| v.as_object()) {
        for (key, entry) in obj {
            let Some(q) = node_index(&nodes, key).or_else(|| key.parse::<u32>().ok()) else {
                continue;
            };
            let slot = qubits.entry(q).or_default();
            if let Some(mat) = entry.as_array() {
                if mat.len() >= 2 {
                    if let (Some(r0), Some(r1)) = (mat[0].as_array(), mat[1].as_array()) {
                        if r0.len() >= 2 {
                            slot.prob_meas1_prep0 = sanitize_readout(r0[1].as_f64());
                        }
                        if !r1.is_empty() {
                            slot.prob_meas0_prep1 = sanitize_readout(r1[0].as_f64());
                        }
                    }
                }
            }
        }
    }

    let mut default_error_2q = None;
    let mut t1 = None;
    let mut t2 = None;
    let mut per_t1: BTreeMap<u32, f64> = BTreeMap::new();
    let mut per_t2: BTreeMap<u32, f64> = BTreeMap::new();
    let mut global_1q = None;
    let mut global_2q = None;
    let mut per_1q: BTreeMap<u32, f64> = BTreeMap::new();
    let mut per_2q: BTreeMap<(u32, u32), f64> = BTreeMap::new();

    if let Some(misc) = raw.get("misc").and_then(|v| v.as_object()) {
        if let Some(v) = misc.get("fidelity_2q_error").and_then(|x| x.as_f64()) {
            default_error_2q = sanitize_error(Some(v));
        }
        // `t1_times` / characterisation first, then `t1_s`, then `t1_us`, so an
        // explicit microsecond scalar or map still wins over a seconds fallback.
        for key in ["t1_times", "t1_times_s", "t1_times_us", "t1", "T1"] {
            if let Some(node) = misc.get(key) {
                absorb_coherence(&nodes, key, node, &mut t1, &mut per_t1);
            }
        }
        for key in ["t2_times", "t2_times_s", "t2_times_us", "t2", "T2"] {
            if let Some(node) = misc.get(key) {
                absorb_coherence(&nodes, key, node, &mut t2, &mut per_t2);
            }
        }
        if let Some(characterisation) = misc.get("characterisation").and_then(|v| v.as_object()) {
            for (key, node) in characterisation {
                let lower = key.to_ascii_lowercase();
                if lower.contains("t1") {
                    absorb_coherence(&nodes, key, node, &mut t1, &mut per_t1);
                } else if lower.contains("t2") {
                    absorb_coherence(&nodes, key, node, &mut t2, &mut per_t2);
                }
            }
        }
        for key in ["t1_s", "t1_us"] {
            if let Some(node) = misc.get(key) {
                absorb_coherence(&nodes, key, node, &mut t1, &mut per_t1);
            }
        }
        for key in ["t2_s", "t2_us"] {
            if let Some(node) = misc.get(key) {
                absorb_coherence(&nodes, key, node, &mut t2, &mut per_t2);
            }
        }

        if let Some(gate_times) = misc.get("gate_times").and_then(|v| v.as_object()) {
            for (gate, node) in gate_times {
                let two_q = is_two_qubit_gate(gate);
                if two_q {
                    absorb_duration(
                        &nodes,
                        gate,
                        node,
                        true,
                        &mut global_2q,
                        &mut per_1q,
                        &mut per_2q,
                    );
                } else {
                    absorb_duration(
                        &nodes,
                        gate,
                        node,
                        false,
                        &mut global_1q,
                        &mut per_1q,
                        &mut per_2q,
                    );
                }
            }
        }
        for key in [
            "gate_time_1q",
            "gate_time_1q_s",
            "gate_time_1q_us",
            "gate_time_1q_ns",
        ] {
            if let Some(node) = misc.get(key) {
                absorb_duration(
                    &nodes,
                    key,
                    node,
                    false,
                    &mut global_1q,
                    &mut per_1q,
                    &mut per_2q,
                );
            }
        }
        for key in [
            "gate_time_2q",
            "gate_time_2q_s",
            "gate_time_2q_us",
            "gate_time_2q_ns",
        ] {
            if let Some(node) = misc.get(key) {
                absorb_duration(
                    &nodes,
                    key,
                    node,
                    true,
                    &mut global_2q,
                    &mut per_1q,
                    &mut per_2q,
                );
            }
        }
    }

    for (q, slot) in qubits.iter_mut() {
        if let Some(us) = per_t1.get(q) {
            slot.t1_us = Some(*us);
        } else if slot.t1_us.is_none() {
            slot.t1_us = t1;
        }
        if let Some(us) = per_t2.get(q) {
            slot.t2_us = Some(*us);
        } else if slot.t2_us.is_none() {
            slot.t2_us = t2;
        }
        if slot.gate_time_1q_ns.is_none() {
            slot.gate_time_1q_ns = per_1q.get(q).copied().or(global_1q).or(Some(DEFAULT_1Q_NS));
        }
    }
    for edge in &mut edges {
        if edge.gate_time_2q_ns.is_none() {
            edge.gate_time_2q_ns = edge_duration(&per_2q, edge.q0, edge.q1)
                .or(global_2q)
                .or(Some(DEFAULT_2Q_NS));
        }
    }
    for ((q0, q1), ns) in &per_2q {
        let known = edges
            .iter()
            .any(|edge| (edge.q0 == *q0 && edge.q1 == *q1) || (edge.q0 == *q1 && edge.q1 == *q0));
        if !known {
            edges.push(EdgeCalibration {
                q0: *q0,
                q1: *q1,
                error_2q: default_error_2q.unwrap_or(0.0),
                gate_time_2q_ns: Some(*ns),
            });
        }
    }

    let calib = HardwareCalibration {
        default_error_1q: None,
        default_error_2q,
        default_gate_time_1q_ns: global_1q.or(if per_1q.is_empty() {
            Some(DEFAULT_1Q_NS)
        } else {
            None
        }),
        default_gate_time_2q_ns: global_2q.or(if per_2q.is_empty() {
            Some(DEFAULT_2Q_NS)
        } else {
            None
        }),
        qubits,
        edges,
        applied_layout: None,
    };
    apply_layout(calib, layout)
}

fn is_two_qubit_gate(name: &str) -> bool {
    matches!(
        name.trim().to_ascii_lowercase().as_str(),
        "cx" | "cz" | "zzphase" | "zzmax" | "ecr"
    )
}

fn edge_duration(times: &BTreeMap<(u32, u32), f64>, q0: u32, q1: u32) -> Option<f64> {
    times
        .get(&(q0, q1))
        .or_else(|| times.get(&(q1, q0)))
        .copied()
}

/// `t1_times` / `t2_times` without a unit: a value in `(0, 1)` is seconds
/// (a superconducting coherence of `50e-6` s). A value of `1` or more is
/// already microseconds. `t1_s` / `t1_us` and an explicit `unit` stay authoritative,
/// so a 2 s scalar still becomes `2e6` µs.
fn coherence_us(key: &str, value: f64, unit: Option<&str>) -> Option<f64> {
    if let Some(unit) = unit.map(str::trim).filter(|text| !text.is_empty()) {
        let unit = if unit.eq_ignore_ascii_case("sec") {
            "s"
        } else {
            unit
        };
        return sanitize_positive(to_us(value, Some(unit)));
    }
    let key = key.to_ascii_lowercase();
    if key.ends_with("_us") {
        return sanitize_positive(Some(value));
    }
    if key.ends_with("_ms") {
        return sanitize_positive(to_us(value, Some("ms")));
    }
    if key.ends_with("_ns") {
        return sanitize_positive(to_us(value, Some("ns")));
    }
    if key.ends_with("_s") {
        return sanitize_positive(to_us(value, Some("s")));
    }
    if value > 0.0 && value < 1.0 {
        return sanitize_positive(to_us(value, Some("s")));
    }
    sanitize_positive(Some(value))
}

fn absorb_coherence(
    nodes: &[Value],
    key: &str,
    node: &Value,
    global: &mut Option<f64>,
    per_qubit: &mut BTreeMap<u32, f64>,
) {
    if let Some(value) = node.as_f64() {
        if let Some(us) = coherence_us(key, value, None) {
            *global = Some(us);
        }
        return;
    }
    if let Some(items) = node.as_array() {
        for (index, item) in items.iter().enumerate() {
            if let Some(us) = coherence_item_us(key, item) {
                per_qubit.insert(index as u32, us);
            }
        }
        return;
    }
    let Some(obj) = node.as_object() else {
        return;
    };
    if obj.contains_key("value") {
        if let Some((value, unit)) = parse_valued(node) {
            if let Some(us) = coherence_us(key, value, unit) {
                *global = Some(us);
            }
        }
        return;
    }
    for (label, item) in obj {
        let Some(qubit) = node_index(nodes, label).or_else(|| label.parse::<u32>().ok()) else {
            continue;
        };
        if let Some(us) = coherence_item_us(key, item) {
            per_qubit.insert(qubit, us);
        }
    }
}

fn coherence_item_us(key: &str, node: &Value) -> Option<f64> {
    let (value, unit) = parse_valued(node)?;
    coherence_us(key, value, unit)
}

/// Explicit `_ns` / `_us` / `_s` suffixes (and a `unit` field) win.
/// A generic `gate_times` number below `1e-3` is seconds; a larger bare
/// number is already nanoseconds.
fn duration_ns(key: &str, value: f64, unit: Option<&str>) -> Option<f64> {
    if let Some(unit) = unit.map(str::trim).filter(|text| !text.is_empty()) {
        let unit = if unit.eq_ignore_ascii_case("sec") {
            "s"
        } else {
            unit
        };
        return sanitize_positive(to_ns(value, Some(unit)));
    }
    let key = key.to_ascii_lowercase();
    if key.ends_with("_ns") {
        return sanitize_positive(Some(value));
    }
    if key.ends_with("_us") {
        return sanitize_positive(to_ns(value, Some("us")));
    }
    if key.ends_with("_ms") {
        return sanitize_positive(to_ns(value, Some("ms")));
    }
    if key.ends_with("_s") {
        return sanitize_positive(to_ns(value, Some("s")));
    }
    if value > 0.0 && value < 1.0e-3 {
        return sanitize_positive(to_ns(value, Some("s")));
    }
    sanitize_positive(Some(value))
}

fn absorb_duration(
    nodes: &[Value],
    key: &str,
    node: &Value,
    two_qubit: bool,
    global: &mut Option<f64>,
    per_qubit: &mut BTreeMap<u32, f64>,
    per_edge: &mut BTreeMap<(u32, u32), f64>,
) {
    if let Some(value) = node.as_f64() {
        if let Some(ns) = duration_ns(key, value, None) {
            *global = Some(ns);
        }
        return;
    }
    let Some(obj) = node.as_object() else {
        return;
    };
    if obj.contains_key("value") {
        if let Some((value, unit)) = parse_valued(node) {
            if let Some(ns) = duration_ns(key, value, unit) {
                *global = Some(ns);
            }
        }
        return;
    }
    for (label, item) in obj {
        let ns = if let Some(value) = item.as_f64() {
            duration_ns(key, value, None)
        } else if let Some((value, unit)) = parse_valued(item) {
            duration_ns(key, value, unit)
        } else {
            None
        };
        let Some(ns) = ns else {
            continue;
        };
        if two_qubit {
            if let Some((q0, q1)) = parse_edge_key(label, nodes) {
                let pair = if q0 <= q1 { (q0, q1) } else { (q1, q0) };
                per_edge.insert(pair, ns);
            }
        } else if let Some(qubit) = node_index(nodes, label).or_else(|| label.parse::<u32>().ok()) {
            per_qubit.insert(qubit, ns);
        }
    }
}
