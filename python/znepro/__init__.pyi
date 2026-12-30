from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

BitOrder = Literal["q0_left", "q0_right", "braket", "qiskit", "cirq", "pytket"]

__version__: str
DEFAULT_BASE_URL: str
USER_AGENT: str

def seal_envelope(
    plaintext_bytes: bytes,
    key_hex_or_b64: str | bytes,
    nonce: bytes | None = None,
) -> bytes: ...
def open_envelope(blob: bytes, key_hex_or_b64: str | bytes) -> bytes: ...
def canonical_job_bytes(payload_json: str) -> bytes: ...
def canonicalize_qasm(qasm: str) -> str: ...
def qasm_gates(qasm: str) -> list[tuple[str, list[int], list[float]]]: ...
def normalize_counts_bit_order(
    counts: Mapping[str, int],
    bit_order: BitOrder = "q0_left",
    *,
    num_qubits: int | None = None,
) -> dict[str, int]: ...
def counts_from_qiskit(source: Any, *, num_qubits: int | None = None) -> dict[str, int]: ...
def counts_from_braket(source: Any, *, num_qubits: int | None = None) -> dict[str, int]: ...
PATH_CLIENT_TASK_INIT: str
PATH_CLIENT_TASK_COMMIT: str
PATH_TASKS: str

class HardwareCalibration:
    applied_layout: list[int] | None
    def to_json(self, pretty: bool = False) -> str: ...
    def remap(
        self,
        *,
        logical_to_physical: Sequence[int] | None = None,
        physical_to_logical: Mapping[int, int] | None = None,
    ) -> HardwareCalibration: ...
    def qubit_count(self) -> int: ...
    def edge_count(self) -> int: ...
    def __repr__(self) -> str: ...

def extract_from_iqm(source: Any, layout: Any = None) -> HardwareCalibration: ...
def extract_from_qiskit(source: Any, layout: Any = None) -> HardwareCalibration: ...
def extract_from_braket(source: Any, layout: Any = None) -> HardwareCalibration: ...
def extract_from_cirq(
    source: Any,
    qubit_order: Sequence[str] | None = None,
    layout: Any = None,
) -> HardwareCalibration: ...
def extract_from_pytket(source: Any, layout: Any = None) -> HardwareCalibration: ...
def build_neutral_atom_calibration(
    num_qubits: int,
    *,
    cz_fidelity: float = 0.995,
    single_qubit_fidelity: float = 0.9992,
    t1_s: float = 4.0,
    t2_ms: float = 15.0,
    cz_duration_ns: float = 400.0,
    single_qubit_duration_ns: float = 1000.0,
    readout_error: float = 0.008,
    atom_loss_prob: float = 0.004,
) -> HardwareCalibration: ...
def auto_extract_calibration(source: Any, layout: Any = None) -> HardwareCalibration: ...

Transport = Callable[[str, str, bytes | None, dict[str, str], float], tuple[int, bytes]]

class ZNEProTaskFailed(RuntimeError):
    task_id: str
    code: str | None
    full_message: str
    def __init__(self, task_id: str, code: str | None, full_message: str) -> None: ...

class MitigationResult(dict[str, Any]):
    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> MitigationResult: ...
    @property
    def metrics(self) -> dict[str, Any]: ...
    @property
    def mitigated_expectation(self) -> float | None: ...
    @property
    def raw_expectation(self) -> float | None: ...
    @property
    def std_error(self) -> float | None: ...
    @property
    def mitigation_applied(self) -> bool | None: ...
    @property
    def billing_mode(self) -> str | None: ...
    @property
    def bounds_applied(self) -> bool | None: ...
    @property
    def clipped_terms(self) -> list[str] | None: ...
    @property
    def quality_warning(self) -> str | None: ...
    @property
    def joint_terms(self) -> dict[str, float]: ...
    @property
    def joint_term_details(self) -> dict[str, dict[str, Any]]: ...
    @property
    def raw_energy(self) -> float | None: ...
    @property
    def mitigated_energy(self) -> float | None: ...
    @property
    def calibration_applied(self) -> bool | None: ...
    @property
    def job_id(self) -> str | None: ...
    @property
    def engine_version(self) -> str | None: ...
    def __getitem__(self, key: str) -> Any: ...
    def get(self, key: str, default: Any = None) -> Any: ...
    def __contains__(self, key: object) -> bool: ...
    def to_dict(self) -> dict[str, Any]: ...
    def compute_weighted_energy(
        self,
        hamiltonian: Mapping[str, float] | Sequence[tuple[float, str]],
        offset: float = 0.0,
    ) -> float: ...

class ZNEProClient:
    base_url: str
    api_key: str | None
    timeout_s: float
    transport: Transport
    def __init__(
        self,
        base_url: str = ...,
        api_key: str | None = None,
        timeout_s: float = 120.0,
        transport: Transport | None = None,
    ) -> None: ...
    @staticmethod
    def build_job_json(
        qasm: str,
        counts: Mapping[str, int],
        *,
        observable: str | None = None,
        observables: Sequence[str] | None = None,
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        clip_box: bool | None = None,
        backend_name: str | None = None,
        bit_order: BitOrder = "q0_left",
    ) -> str: ...
    @staticmethod
    def build_histogram_job_json(
        qasm: str,
        counts: Mapping[str, int],
        *,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        clip_box: bool | None = None,
        backend_name: str | None = None,
        observable: str | None = None,
        observables: Sequence[str] | None = None,
        shots: int | None = None,
        bit_order: BitOrder = "q0_left",
    ) -> str: ...
    @staticmethod
    def build_multi_scale_job_json(
        qasm: str,
        noise_scales: Sequence[float],
        shots: int,
        *,
        expectations: Sequence[float] | None = None,
        pauli_expectations: Mapping[str, Sequence[float]] | None = None,
        counts: Mapping[str, int] | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        bit_order: BitOrder = "q0_left",
    ) -> str: ...
    def create_ticket(
        self,
        target_observable: str,
        *,
        hardware_backend: str | None = None,
    ) -> dict[str, Any]: ...
    def upload_payload(
        self,
        upload_presigned_url: str,
        payload_json: str,
        encryption_key_hex: str | None = None,
    ) -> int: ...
    def commit_ticket(self, task_id: str) -> dict[str, Any]: ...
    def poll_ticket(
        self,
        *,
        task_id: str,
        output_presigned_url: str | None,
        encryption_key_hex: str | None = None,
        poll_interval_s: float = 1.0,
        max_wait_s: float = 120.0,
    ) -> MitigationResult: ...
    def submit_and_wait(
        self,
        payload_json: str,
        *,
        observable: str,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        bit_order: BitOrder = "q0_left",
    ) -> MitigationResult: ...
    def submit_job(
        self,
        qasm: str,
        counts: Mapping[str, int],
        *,
        observable: str,
        observables: Sequence[str] | None = None,
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        clip_box: bool | None = None,
        backend_name: str | None = None,
        bit_order: BitOrder = "q0_left",
    ) -> MitigationResult: ...
    def mitigate_json(
        self,
        payload: str,
        *,
        observable: str = "Z",
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        bit_order: BitOrder = "q0_left",
    ) -> str: ...
    def mitigate(
        self,
        qasm: str,
        counts: Mapping[str, int],
        *,
        observable: str = "Z",
        observables: Sequence[str] | None = None,
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        bit_order: BitOrder = "q0_left",
    ) -> Any: ...
