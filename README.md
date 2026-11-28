# wemm-native-win64-builder

Open-source Windows x64 (`CPU` & `CUDA 12`) CI builder for [Tencent/WeMM-Video](https://github.com/Tencent/WeMM-Video) (`wemm-native.exe`, based on pinned `llama.cpp`).

- **Upstream License**: Tencent/WeMM-Video (Apache-2.0), llama.cpp (MIT)
- **Artifacts**:
  - `wemm-native-win64-cpu-v<version>.zip`
  - `wemm-native-win64-cuda12-v<version>.zip`

Each archive contains `wemm-native.exe`, required runtime DLLs, `LICENSE`, `THIRD_PARTY_NOTICES.md`, and a SHA-256 `bundle-manifest.json`.
