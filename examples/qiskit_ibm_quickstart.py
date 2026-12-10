"""Extract an IBM BackendV2 calibration and submit one R2 ticket.

Set ZNEPRO_API_KEY to a znepro_live_... key from https://www.znepro.com
or from an AWS Marketplace subscription (https://www.znepro.com/aws/login).
The same client call accepts either key.
"""

from __future__ import annotations

import os

from znepro import ZNEProClient, extract_from_qiskit


def main() -> None:
    from qiskit_ibm_runtime import QiskitRuntimeService

    service = QiskitRuntimeService()
    backend_name = os.environ.get("QISKIT_BACKEND", "ibm_fez")
    backend = service.backend(backend_name)
    # Pass the transpiled circuit, or an explicit physical index list, as layout.
    calibration = extract_from_qiskit(backend, layout=None)
    client = ZNEProClient(api_key=os.environ["ZNEPRO_API_KEY"])
    # These literal counts are q0_left. Pass bit_order="qiskit" for get_counts() keys.
    result = client.submit_job(
        qasm="OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg q[2];\nh q[0];\ncx q[0],q[1];\n",
        counts={"00": 3100, "01": 400, "10": 350, "11": 150},
        shots=4000,
        observable="ZZ",
        hardware_backend=backend_name,
        calibration=calibration,
    )
    print(result.mitigated_expectation)


if __name__ == "__main__":
    main()
