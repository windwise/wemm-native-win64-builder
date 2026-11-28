"""Apply minimal Windows MSVC portability patches to Tencent/WeMM-Video/native."""
import hashlib
import json
from pathlib import Path
import sys


WIN32_PIPE_PROCESS = r'''#ifdef _WIN32
inline std::string & ffmpeg_bin_override() {
    static std::string value;
    return value;
}
inline std::string & ffprobe_bin_override() {
    static std::string value;
    return value;
}
inline std::string resolve_ffmpeg_cmd() {
    return ffmpeg_bin_override().empty() ? std::string("ffmpeg") : ffmpeg_bin_override();
}
inline std::string resolve_ffprobe_cmd() {
    return ffprobe_bin_override().empty() ? std::string("ffprobe") : ffprobe_bin_override();
}

inline std::string quote_win32_arg(const std::string & arg) {
    if (!arg.empty() && arg.find_first_of(" \t\n\v\"") == std::string::npos) return arg;
    std::string out = "\"";
    for (auto it = arg.begin(); ; ++it) {
        size_t backslashes = 0;
        while (it != arg.end() && *it == '\\') { ++it; ++backslashes; }
        if (it == arg.end()) {
            out.append(backslashes * 2, '\\');
            break;
        } else if (*it == '"') {
            out.append(backslashes * 2 + 1, '\\');
            out.push_back('"');
        } else {
            out.append(backslashes, '\\');
            out.push_back(*it);
        }
    }
    out.push_back('"');
    return out;
}

class pipe_process {
    HANDLE proc = nullptr;
    HANDLE output = nullptr;
public:
    pipe_process(std::vector<std::string> arguments, const std::string & log) {
        SECURITY_ATTRIBUTES sa{};
        sa.nLength = sizeof(sa);
        sa.bInheritHandle = TRUE;
        HANDLE read_h = nullptr, write_h = nullptr;
        if (!CreatePipe(&read_h, &write_h, &sa, 0))
            throw std::runtime_error("Cannot create decoder pipe");
        SetHandleInformation(read_h, HANDLE_FLAG_INHERIT, 0);

        HANDLE log_h = CreateFileA(
            log.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
            &sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (log_h == INVALID_HANDLE_VALUE) {
            CloseHandle(read_h);
            CloseHandle(write_h);
            throw std::runtime_error("Cannot open decoder log: " + log);
        }

        std::string cmdline;
        for (size_t i = 0; i < arguments.size(); ++i) {
            if (i) cmdline.push_back(' ');
            cmdline += quote_win32_arg(arguments[i]);
        }
        std::vector<char> mutable_cmd(cmdline.begin(), cmdline.end());
        mutable_cmd.push_back('\0');

        STARTUPINFOA si{};
        si.cb = sizeof(si);
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
        si.hStdOutput = write_h;
        si.hStdError = log_h;

        PROCESS_INFORMATION pi{};
        BOOL ok = CreateProcessA(
            nullptr, mutable_cmd.data(), nullptr, nullptr, TRUE,
            CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi);
        CloseHandle(write_h);
        CloseHandle(log_h);
        if (!ok) {
            DWORD err = GetLastError();
            CloseHandle(read_h);
            throw std::runtime_error("Cannot start decoder (Win32 error " + std::to_string(err) + ")");
        }
        CloseHandle(pi.hThread);
        proc = pi.hProcess;
        output = read_h;
    }
    pipe_process(const pipe_process &) = delete;
    ~pipe_process() {
        if (output) { CloseHandle(output); output = nullptr; }
        if (proc) {
            TerminateProcess(proc, 1);
            WaitForSingleObject(proc, 5000);
            CloseHandle(proc);
            proc = nullptr;
        }
    }
    size_t read_bytes(uint8_t * buffer, size_t size) {
        size_t used = 0;
        while (used < size) {
            DWORD to_read = static_cast<DWORD>(std::min<size_t>(size - used, 64 * 1024));
            DWORD got = 0;
            BOOL ok = ReadFile(output, buffer + used, to_read, &got, nullptr);
            if (!ok) {
                DWORD err = GetLastError();
                if (err == ERROR_BROKEN_PIPE) break;
                throw std::runtime_error("Decoder pipe read failed (Win32 error " + std::to_string(err) + ")");
            }
            if (got == 0) break;
            used += got;
        }
        return used;
    }
    std::string capture(size_t maximum = 4 * 1024 * 1024) {
        std::string result;
        std::array<uint8_t, 4096> bytes;
        for (;;) {
            const auto n = read_bytes(bytes.data(), bytes.size());
            if (!n) break;
            if (result.size() + n > maximum) throw std::runtime_error("Probe output exceeds metadata limit");
            result.append(reinterpret_cast<const char *>(bytes.data()), n);
        }
        finish();
        return result;
    }
    void finish() {
        if (!proc) return;
        WaitForSingleObject(proc, INFINITE);
        DWORD code = 1;
        BOOL ok = GetExitCodeProcess(proc, &code);
        CloseHandle(proc);
        proc = nullptr;
        if (!ok || code != 0)
            throw std::runtime_error("FFmpeg/FFprobe failed; inspect native decoder log");
    }
};
#else
inline std::string & ffmpeg_bin_override() {
    static std::string value;
    return value;
}
inline std::string & ffprobe_bin_override() {
    static std::string value;
    return value;
}
inline std::string resolve_ffmpeg_cmd() {
    return ffmpeg_bin_override().empty() ? std::string("ffmpeg") : ffmpeg_bin_override();
}
inline std::string resolve_ffprobe_cmd() {
    return ffprobe_bin_override().empty() ? std::string("ffprobe") : ffprobe_bin_override();
}
'''


def patch_native_video(path: Path):
    text = path.read_text(encoding='utf-8')
    old_headers = (
        "#include <spawn.h>\n"
        "#include <sstream>\n"
        "#include <stdexcept>\n"
        "#include <string>\n"
        "#include <vector>\n"
        "#include <sys/wait.h>\n"
        "#include <unistd.h>\n"
        "#include <fcntl.h>\n\n"
        "extern char ** environ;\n"
    )
    new_headers = (
        "#include <sstream>\n"
        "#include <stdexcept>\n"
        "#include <string>\n"
        "#include <vector>\n"
        "#ifdef _WIN32\n"
        "#ifndef NOMINMAX\n"
        "#define NOMINMAX\n"
        "#endif\n"
        "#ifndef WIN32_LEAN_AND_MEAN\n"
        "#define WIN32_LEAN_AND_MEAN\n"
        "#endif\n"
        "#include <windows.h>\n"
        "#else\n"
        "#include <spawn.h>\n"
        "#include <sys/wait.h>\n"
        "#include <unistd.h>\n"
        "#include <fcntl.h>\n"
        "extern char ** environ;\n"
        "#endif\n"
    )
    assert old_headers in text, "native_video.h header block mismatch"
    text = text.replace(old_headers, new_headers, 1)

    start_marker = "class pipe_process {"
    end_marker = "\ninline int round_even("
    assert start_marker in text and end_marker in text, "native_video.h pipe_process markers not found"
    i0 = text.index(start_marker)
    i1 = text.index(end_marker)
    posix_class = text[i0:i1]
    text = text[:i0] + WIN32_PIPE_PROCESS + "\n" + posix_class + "\n#endif\n" + text[i1:]

    text = text.replace('pipe_process probe({"ffprobe",', 'pipe_process probe({resolve_ffprobe_cmd(),')
    text = text.replace('pipe_process counter({"ffprobe",', 'pipe_process counter({resolve_ffprobe_cmd(),')
    text = text.replace('pipe_process decode({"ffmpeg",', 'pipe_process decode({resolve_ffmpeg_cmd(),')
    text = text.replace('"-vsync","0"', '"-fps_mode","passthrough"')

    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def patch_native_audio_features(path: Path):
    text = path.read_text(encoding='utf-8')
    old = 'wemm_video::pipe_process process({"ffmpeg",'
    new = 'wemm_video::pipe_process process({wemm_video::resolve_ffmpeg_cmd(),'
    assert old in text, "native_audio_features.h ffmpeg call mismatch"
    text = text.replace(old, new, 1)
    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def patch_native_cli(path: Path):
    text = path.read_text(encoding='utf-8')
    old_opt = '            else if (key == "--audio-proj") audio_projector=value;'
    new_opt = (
        '            else if (key == "--audio-proj" || key == "--audio-model") audio_projector=value;\n'
        '            else if (key == "--ffmpeg-path") {\n'
        '                wemm_video::ffmpeg_bin_override() = value;\n'
        '                if (wemm_video::ffprobe_bin_override().empty()) {\n'
        '                    fs::path sibling = fs::path(value).parent_path() / "ffprobe.exe";\n'
        '                    if (fs::is_regular_file(sibling)) wemm_video::ffprobe_bin_override() = sibling.string();\n'
        '                }\n'
        '            }\n'
        '            else if (key == "--ffprobe-path") wemm_video::ffprobe_bin_override() = value;'
    )
    assert old_opt in text, "native_cli.h --audio-proj anchor not found"
    text = text.replace(old_opt, new_opt, 1)

    old_ctx = '            else if (key == "--context") context = std::stoi(value);'
    new_ctx = '            else if (key == "--context" || key == "--ctx-size") context = std::stoi(value);'
    assert old_ctx in text, "native_cli.h --context anchor not found"
    text = text.replace(old_ctx, new_ctx, 1)

    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def patch_native_audio_tool(path: Path):
    text = path.read_text(encoding='utf-8')
    old_inc = '#include <execinfo.h>\n'
    new_inc = '#ifndef _WIN32\n#include <execinfo.h>\n#endif\n'
    assert old_inc in text, "native_audio_tool.cpp execinfo.h not found"
    text = text.replace(old_inc, new_inc, 1)

    old_sig = (
        '    std::signal(SIGSEGV,[](int signum) {\n'
        '        void * frames[48];const int count=backtrace(frames,48);\n'
        '        backtrace_symbols_fd(frames,count,STDERR_FILENO);_exit(128+signum);\n'
        '    });\n'
    )
    new_sig = '#ifndef _WIN32\n' + old_sig + '#endif\n'
    assert old_sig in text, "native_audio_tool.cpp SIGSEGV block not found"
    text = text.replace(old_sig, new_sig, 1)

    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def patch_native_audio_pipeline(path: Path):
    text = path.read_text(encoding='utf-8')
    old = 'positions.insert(positions.end(),{p.t,p.y,p.x});'
    new = 'positions.insert(positions.end(),{static_cast<int32_t>(p.t),static_cast<int32_t>(p.y),static_cast<int32_t>(p.x)});'
    assert old in text, "native_audio_pipeline.h positions.insert anchor not found"
    text = text.replace(old, new, 1)
    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def patch_native_runner(path: Path):
    text = path.read_text(encoding='utf-8')
    old_env = (
        '            if (!std::getenv("GGML_CUDA_DISABLE_GRAPHS")) setenv("GGML_CUDA_DISABLE_GRAPHS","1",0);\n'
        '            if (!std::getenv("GGML_CUDA_CUBLAS_COMPUTE_TYPE")) setenv("GGML_CUDA_CUBLAS_COMPUTE_TYPE","f32",0);'
    )
    new_env = (
        '#ifdef _WIN32\n'
        '            if (!std::getenv("GGML_CUDA_DISABLE_GRAPHS")) _putenv_s("GGML_CUDA_DISABLE_GRAPHS","1");\n'
        '            if (!std::getenv("GGML_CUDA_CUBLAS_COMPUTE_TYPE")) _putenv_s("GGML_CUDA_CUBLAS_COMPUTE_TYPE","f32");\n'
        '#else\n'
        '            if (!std::getenv("GGML_CUDA_DISABLE_GRAPHS")) setenv("GGML_CUDA_DISABLE_GRAPHS","1",0);\n'
        '            if (!std::getenv("GGML_CUDA_CUBLAS_COMPUTE_TYPE")) setenv("GGML_CUDA_CUBLAS_COMPUTE_TYPE","f32",0);\n'
        '#endif'
    )
    assert old_env in text, "native_runner.cpp setenv anchor not found"
    text = text.replace(old_env, new_env, 1)

    old_pos = 'checked_positions.insert(checked_positions.end(), {pos.t, pos.y, pos.x});'
    new_pos = 'checked_positions.insert(checked_positions.end(), {static_cast<int32_t>(pos.t), static_cast<int32_t>(pos.y), static_cast<int32_t>(pos.x)});'
    assert old_pos in text, "native_runner.cpp checked_positions.insert anchor not found"
    text = text.replace(old_pos, new_pos, 1)

    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def patch_cmake(path: Path):
    text = path.read_text(encoding='utf-8')
    anchor = 'set(CMAKE_CXX_STANDARD_REQUIRED ON)\n'
    inject = (
        'set(CMAKE_CXX_STANDARD_REQUIRED ON)\n'
        'if(WIN32)\n'
        '    add_compile_definitions(_CRT_SECURE_NO_WARNINGS NOMINMAX WIN32_LEAN_AND_MEAN)\n'
        'endif()\n'
    )
    assert anchor in text, "CMakeLists.txt anchor not found"
    text = text.replace(anchor, inject, 1)
    path.write_text(text, encoding='utf-8')
    print(f"Patched {path}")


def refresh_source_manifest(native_dir: Path):
    manifest_path = native_dir / 'source_manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    for rel, entry in manifest['files'].items():
        fp = native_dir / rel
        data = fp.read_bytes()
        entry['bytes'] = len(data)
        entry['sha256'] = hashlib.sha256(data).hexdigest()
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f"Refreshed {manifest_path}")


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: patch_windows.py <WeMM-Video/native>")
    native_dir = Path(sys.argv[1]).resolve()
    patch_native_video(native_dir / 'include' / 'native_video.h')
    patch_native_audio_features(native_dir / 'include' / 'native_audio_features.h')
    patch_native_audio_pipeline(native_dir / 'include' / 'native_audio_pipeline.h')
    patch_native_cli(native_dir / 'include' / 'native_cli.h')
    patch_native_runner(native_dir / 'src' / 'native_runner.cpp')
    patch_native_audio_tool(native_dir / 'src' / 'native_audio_tool.cpp')
    patch_cmake(native_dir / 'CMakeLists.txt')
    refresh_source_manifest(native_dir)
    print("All Windows patches applied successfully.")


if __name__ == '__main__':
    main()
