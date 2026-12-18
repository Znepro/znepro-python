//! Vendor calibration extractors and automatic schema detection.

mod braket;
mod cirq;
mod iqm;
mod neutral_atom;
mod pytket;
mod qiskit;

pub use braket::extract_from_braket_json;
pub use cirq::{extract_from_cirq_json, extract_from_cirq_json_with_order};
pub use iqm::extract_from_iqm_json;
pub use neutral_atom::{build_neutral_atom_calibration, NeutralAtomConfig};
pub use pytket::extract_from_pytket_json;
pub use qiskit::extract_from_qiskit_json;

use serde_json::Value;

use crate::layout::QubitLayout;
use crate::schema::{ClientError, HardwareCalibration};

/// Convert a duration with an optional unit label into microseconds.
pub(crate) fn to_us(value: f64, unit: Option<&str>) -> Option<f64> {
    if !value.is_finite() {
        return None;
    }
    let scale = match unit.map(|u| u.trim().to_ascii_lowercase()).as_deref() {
        None | Some("") | Some("us") | Some("µs") | Some("μs") => 1.0,
        Some("s") | Some("sec") => 1.0e6,
        Some("ms") => 1.0e3,
        Some("ns") => 1.0e-3,
        _ => 1.0,
    };
    let out = value * scale;
    if out.is_finite() && out > 0.0 {
        Some(out)
    } else {
        None
    }
}

/// Convert a duration with an optional unit label into nanoseconds.
pub(crate) fn to_ns(value: f64, unit: Option<&str>) -> Option<f64> {
    if !value.is_finite() {
        return None;
    }
    let scale = match unit.map(|u| u.trim().to_ascii_lowercase()).as_deref() {
        None | Some("") | Some("ns") => 1.0,
        Some("s") | Some("sec") => 1.0e9,
        Some("ms") => 1.0e6,
        Some("us") | Some("µs") | Some("μs") => 1.0e3,
        _ => 1.0,
    };
    let out = value * scale;
    if out.is_finite() && out > 0.0 {
        Some(out)
    } else {
        None
    }
}

/// Parse a JSON number that may be wrapped as `{"value": x, "unit": "s"}`.
pub(crate) fn parse_valued(node: &Value) -> Option<(f64, Option<&str>)> {
    if let Some(n) = node.as_f64() {
        return Some((n, None));
    }
    if let Some(obj) = node.as_object() {
        let value = obj.get("value")?.as_f64()?;
        let unit = obj.get("unit").and_then(|u| u.as_str());
        return Some((value, unit));
    }
    None
}

pub(crate) fn apply_layout(
    mut calib: HardwareCalibration,
    layout: Option<&QubitLayout>,
) -> Result<HardwareCalibration, ClientError> {
    calib.populate_defaults_from_medians();
    let calib = calib.sanitize();
    let Some(layout) = layout else {
        return Ok(calib);
    };
    let mut remapped = calib.remap_qubits(&layout.physical_to_logical());
    if !calib.qubits.is_empty() && remapped.qubits.is_empty() {
        return Err(ClientError::msg(
            "layout matched no qubits on the calibration card",
        ));
    }
    remapped.applied_layout = Some(recorded_layout(layout));
    Ok(remapped)
}

/// `layout[logical] = physical`, in logical order.
fn recorded_layout(layout: &QubitLayout) -> Vec<u32> {
    match layout {
        QubitLayout::LogicalToPhysical(list) => list.clone(),
        QubitLayout::PhysicalToLogical(map) => {
            let mut pairs: Vec<(u32, u32)> = map.iter().map(|(&physical, &logical)| (logical, physical)).collect();
            pairs.sort_by_key(|(logical, _)| *logical);
            pairs.into_iter().map(|(_, physical)| physical).collect()
        }
    }
}

/// Inspect top-level JSON and dispatch to the matching vendor extractor.
pub fn auto_extract_calibration_json(
    raw: &Value,
    layout: Option<&QubitLayout>,
) -> Result<HardwareCalibration, ClientError> {
    let raw = unwrap_calibration_snapshot(raw);
    if looks_like_iqm(raw) {
        return extract_from_iqm_json(raw, layout);
    }
    if looks_like_qiskit(raw) {
        return extract_from_qiskit_json(raw, layout);
    }
    if looks_like_braket(raw) {
        return extract_from_braket_json(raw, layout);
    }
    if looks_like_pytket(raw) {
        return extract_from_pytket_json(raw, layout);
    }
    if looks_like_cirq(raw) {
        return extract_from_cirq_json(raw, layout);
    }
    Err(ClientError::UnsupportedSchema)
}

pub(crate) fn unwrap_calibration_snapshot(raw: &Value) -> &Value {
    let mut current = raw;
    for _ in 0..4 {
        let next = peel_calibration_wrapper(current);
        if std::ptr::eq(next, current) {
            break;
        }
        current = next;
    }
    current
}

fn peel_calibration_wrapper(raw: &Value) -> &Value {
    if looks_like_iqm(raw) || looks_like_qiskit(raw) {
        return raw;
    }
    if let Some(inner) = raw.get("calibration_snapshot").filter(|value| value.is_object()) {
        if !snapshot_blocked(raw) {
            return inner;
        }
    }
    if let Some(inner) = qiskit_properties_body(raw) {
        return inner;
    }
    raw
}

fn snapshot_blocked(raw: &Value) -> bool {
    raw.get("format").is_some()
        || raw.get("quality_metric_set").is_some()
        || raw.get("observations").is_some()
        || raw.get("gate_durations").is_some()
        || raw.get("qubits").is_some()
        || raw.get("gates").is_some()
        || raw.get("qubit_properties").is_some()
        || raw.get("operations").is_some()
}

fn qiskit_properties_body(raw: &Value) -> Option<&Value> {
    let inner = raw.get("properties")?;
    if !inner.is_object() {
        return None;
    }
    let ibm = raw.get("format").and_then(Value::as_str) == Some("ibm_backend_properties");
    if ibm || looks_like_qiskit(inner) {
        Some(inner)
    } else {
        None
    }
}

fn looks_like_iqm(raw: &Value) -> bool {
    if raw.get("format").and_then(Value::as_str) == Some("iqm_quality_metric_set") {
        return true;
    }
    if raw.get("quality_metric_set").is_some() || raw.get("gate_durations").is_some() {
        return true;
    }
    raw.get("observations")
        .and_then(Value::as_array)
        .is_some_and(|rows| rows.iter().any(|row| row.get("dut_field").is_some()))
}

fn looks_like_qiskit(raw: &Value) -> bool {
    raw.get("backend_name").is_some()
        || raw.get("qubit_properties").is_some()
        || (raw.get("gates").is_some() && raw.get("qubits").is_some())
        || raw.get("operations").is_some()
}

fn looks_like_braket(raw: &Value) -> bool {
    raw.get("standardized").is_some()
        || raw.pointer("/provider/fidelity").is_some()
        || raw.pointer("/provider/properties/one_qubit").is_some()
        || raw.pointer("/provider/specs").is_some()
}

fn looks_like_pytket(raw: &Value) -> bool {
    raw.get("nodes").is_some()
        && (raw.get("averaged_node_gate_errors").is_some()
            || raw.get("averaged_edge_gate_errors").is_some()
            || raw.get("all_readout_errors").is_some())
}

fn looks_like_cirq(raw: &Value) -> bool {
    raw.get("single_qubit_idle_t1_micros").is_some()
        || raw.get("t1_us").is_some()
        || raw.get("single_qubit_rb_pauli_error_per_gate").is_some()
        || raw.get("two_qubit_cz_pauli_error").is_some()
        || raw
            .get("two_qubit_parallel_sycamore_gate_xeb_pauli_error_per_cycle")
            .is_some()
}
