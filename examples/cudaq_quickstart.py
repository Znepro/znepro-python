"""NVIDIA CUDA-Q sample, then one ZNEPro ticket.

``cudaq.sample`` writes ``bitstring[0]`` as ``q[0]``. ``observable="ZZIII"``
uses that same index: the first Pauli is qubit 0. Install the extra with
``pip install "znepro[cudaq]"``. This file samples locally. It opens a ticket
only when ``ZNEPRO_API_KEY`` is already set.
"""

from __future__ import annotations

import os

import cudaq

from znepro import mitigate_cudaq


@cudaq.kernel
def ghz_kernel():
    qubits = cudaq.qvector(5)
    h(qubits[0])
    x.ctrl(qubits[0], qubits[1])
    x.ctrl(qubits[1], qubits[2])
    x.ctrl(qubits[2], qubits[3])
    x.ctrl(qubits[3], qubits[4])
    mz(qubits)


def main() -> None:
    counts = cudaq.sample(ghz_kernel, shots_count=4000)
    print(dict(counts.items()))
    key = os.environ.get("ZNEPRO_API_KEY", "").strip()
    if not key:
        print("ZNEPRO_API_KEY is unset; no ticket was opened")
        return
    result = mitigate_cudaq(ghz_kernel, counts, observable="ZZIII", api_key=key)
    print(result.mitigated_expectation)


if __name__ == "__main__":
    main()
