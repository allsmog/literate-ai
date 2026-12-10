"""Vendor attribution is not a CUDA target requirement; real evidence survives."""

import hashlib
import tempfile
import unittest
from pathlib import Path

from literate_ai.source_to_specification.inventory import inventory_source
from literate_ai.source_to_specification.skills import (
    builtin_skill_set,
    load_builtin_skill_catalog,
)
from literate_ai.source_to_specification.static_workflow import derive_static_checkout


class SourceInventoryTargetTests(unittest.TestCase):
    def test_vendor_attribution_does_not_imply_cuda_or_mutate_source(self):
        cases = (
            ("portable.cpp", "int cube(int x) { return x*x*x; }\n"),
            ("portable.cpp", "int cuda_counter = 2;\n"),
            ("portable.cpp", "int cudabuffer(int x) { return x; }\n"),
            ("portable.cpp", "int cuinit(int x) { return x; }\n"),
            (
                "portable.rs",
                "// SPDX-FileCopyrightText: Copyright (c) 2026 "
                "NVIDIA CORPORATION & AFFILIATES.\n",
            ),
            (
                "portable.rs",
                "/* SPDX-FileCopyrightText: Copyright (c) 2026 "
                "NVIDIA CORPORATION & AFFILIATES. */\n",
            ),
            (
                "portable.rs",
                "// SPDX-FileCopyrightText: Copyright (c) 2026 "
                "CUDA documentation contributors.\n",
            ),
            (
                "portable.rs",
                "// SPDX-License-Identifier: LicenseRef-CUDA-Attribution\n",
            ),
            (
                "portable.rs",
                "/// SPDX-License-Identifier: LicenseRef-CUDA-Attribution\n",
            ),
            (
                "portable.rs",
                "//! SPDX-License-Identifier: LicenseRef-CUDA-Attribution\n",
            ),
            (
                "portable.rs",
                "/*! SPDX-License-Identifier: LicenseRef-CUDA-Attribution */\n",
            ),
            (
                "portable.rs",
                "\ufeff/* SPDX-FileCopyrightText: Copyright (c) 2026 CUDA */\n",
            ),
            (
                "portable.rs",
                "/*\n * SPDX-FileCopyrightText: Copyright (c) 2026 CUDA\n */\n",
            ),
            (
                "portable.rs",
                "/*\nSPDX-License-Identifier: LicenseRef-CUDA-Attribution\n*/\n",
            ),
            (
                "portable.rs",
                "/* header */ /* SPDX-License-Identifier: LicenseRef-CUDA */\n",
            ),
            (
                "portable.rs",
                "/* SPDX-License-Identifier: MIT */ /*\n"
                " * SPDX-FileCopyrightText: Copyright (c) 2026 CUDA\n"
                " */\n",
            ),
            (
                "portable.rs",
                "/* header */ // SPDX-License-Identifier: LicenseRef-CUDA\n",
            ),
            (
                "portable.rs",
                "/*/\n * SPDX-FileCopyrightText: Copyright (c) 2026 CUDA\n */\n",
            ),
            (
                "portable.py",
                "# Copyright (c) 2026 CUDA documentation contributors\n",
            ),
            ("portable.rs", 'const VENDOR: &str = "NVIDIA";\n'),
            ("nvidia.rs", "// Portable vendor integration without an accelerator.\n"),
        )
        catalog = load_builtin_skill_catalog()
        for name, attribution in cases:
            with (
                self.subTest(name=name, attribution=attribution),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp)
                source = root / name
                payload = (
                    attribution + "pub fn identity(value: u64) -> u64 { value }\n"
                ).encode()
                source.write_bytes(payload)
                before = hashlib.sha256(payload).digest()
                inventory = inventory_source(root)
                self.assertNotIn(
                    "cuda",
                    {
                        signal.flavor_id
                        for signal in inventory.entries[0].flavor_signals
                    },
                )
                derived = derive_static_checkout(
                    source=root,
                    inventory=inventory,
                    origin_attestation_id="fixture-origin",
                    skill_set=builtin_skill_set(catalog, languages=("rust",)),
                    skill_catalog=catalog,
                )
                self.assertNotIn(
                    "cuda", {draft["flavor_id"] for draft in derived.flavor_drafts}
                )
                self.assertTrue(derived.result.observations)
                self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), before)

    def test_cuda_source_compiler_headers_and_apis_remain_detectable(self):
        cases = (
            ("kernel.cu", "__global__ void add() {}\n"),
            ("kernel.cuh", "__device__ int value();\n"),
            ("build.sh", "nvcc -c kernel.cc\n"),
            ("CMakeLists.txt", "find_package(CUDAToolkit REQUIRED)\n"),
            ("host.cpp", "cudaError_t status;\n"),
            ("host.cpp", "cudaStream_t stream;\n"),
            ("host.cpp", "cuModuleLoadData(&module, image);\n"),
            ("host.cpp", "cuModuleLoadDataEx(&module, image, 0, 0, 0);\n"),
            ("host.cpp", "#include <cuda.h>\n"),
            ("host.cpp", "#include <cuda_runtime.h>\n"),
            ("host.cpp", "#include <cuda_runtime_api.h>\n"),
            ("host.cpp", "void allocate() { cudaMalloc(&buffer, 64); }\n"),
            ("host.cpp", "void initialize() { cuInit(0); }\n"),
            (
                "host.cpp",
                "/* SPDX-License-Identifier: MIT */ cudaMalloc(&buffer, 64);\n",
            ),
            (
                "host.cpp",
                "/* SPDX-License-Identifier: LicenseRef-CUDA */"
                "cudaMalloc(&buffer, 64);\n",
            ),
            (
                "host.cpp",
                "/* SPDX-License-Identifier: LicenseRef-CUDA */ // Build with nvcc\n",
            ),
            (
                "host.cpp",
                "/*\n/*/ cudaMalloc(&buffer, 64);\n",
            ),
            (
                "host.cpp",
                "/*\n/*/\nCopyright = cudaMalloc(&buffer, 64);\n",
            ),
            ("host.cpp", "*Copyright = cudaMalloc(&buffer, 64);\n"),
            ("host.cpp", "--Copyright; cudaMalloc(&buffer, 64);\n"),
            ("host.cpp", ";Copyright = cudaMalloc(&buffer, 64);\n"),
            (
                "host.cpp",
                "/*\n * SPDX-License-Identifier: LicenseRef-CUDA\n"
                " * Build with nvcc for this translation unit.\n */\n",
            ),
            ("kernel.cuh", "// SPDX-License-Identifier: LicenseRef-CUDA\n"),
            ("Cargo.toml", "[features]\ncuda = []\n"),
        )
        for name, text in cases:
            with (
                self.subTest(name=name, text=text),
                tempfile.TemporaryDirectory() as tmp,
            ):
                path = Path(tmp) / name
                payload = text.encode()
                path.write_bytes(payload)
                inventory = inventory_source(path)
                self.assertIn(
                    "cuda",
                    {
                        signal.flavor_id
                        for signal in inventory.entries[0].flavor_signals
                    },
                )
                self.assertEqual(path.read_bytes(), payload)

    def test_suffix_comment_attribution_and_bounded_linear_scanning(self):
        negative_cases = (
            (
                "portable.sql",
                "-- SPDX-FileCopyrightText: Copyright (c) 2026 CUDA contributors\n"
                "SELECT 1;\n",
            ),
            (
                "portable.lua",
                "-- Copyright (c) 2026 CUDA documentation contributors\nreturn 1\n",
            ),
            (
                "portable.ini",
                "; SPDX-License-Identifier: LicenseRef-CUDA-Attribution\n"
                "[section]\nkey = value\n",
            ),
            (
                "portable.lisp",
                ";; Copyright (c) 2026 CUDA contributors\n(+ 1 2)\n",
            ),
            # Dense empty block comments stay linear-time without false positives.
            (
                "dense_comments.cpp",
                "/**/" * 32768 + "\n",
            ),
            # Long whitespace after SDK-cased prefix does not backtrack or match.
            (
                "spaces.cpp",
                "cuDriver" + (" " * 65536) + ";\n",
            ),
            # Evidence beyond the 131072-byte bounded scan window stays ignored.
            (
                "bounded.cpp",
                (" " * 131072) + "cudaMalloc(&buffer, 64);\n",
            ),
        )
        for name, text in negative_cases:
            with (
                self.subTest(kind="negative", name=name),
                tempfile.TemporaryDirectory() as tmp,
            ):
                path = Path(tmp) / name
                payload = text.encode()
                path.write_bytes(payload)
                inventory = inventory_source(path)
                self.assertNotIn(
                    "cuda",
                    {
                        signal.flavor_id
                        for signal in inventory.entries[0].flavor_signals
                    },
                )
                self.assertEqual(path.read_bytes(), payload)

        positive_cases = (
            ("query.sql", "-- Build with nvcc helper\nSELECT 1;\n"),
            ("config.ini", "; Requires CUDAToolkit\n[section]\nkey = value\n"),
            (
                "dense_with_call.cpp",
                "/**/" * 16384 + "cudaMalloc(&buffer, 64);\n",
            ),
        )
        for name, text in positive_cases:
            with (
                self.subTest(kind="positive", name=name),
                tempfile.TemporaryDirectory() as tmp,
            ):
                path = Path(tmp) / name
                payload = text.encode()
                path.write_bytes(payload)
                inventory = inventory_source(path)
                self.assertIn(
                    "cuda",
                    {
                        signal.flavor_id
                        for signal in inventory.entries[0].flavor_signals
                    },
                )
                self.assertEqual(path.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
