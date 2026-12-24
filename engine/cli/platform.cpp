// SPDX-License-Identifier: MIT
// The Windows branches have never been compiled or run by the author; see docs/BUILDING.md.
#include "platform.h"

#include <cstdlib>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
// clang-format off
#include <windows.h>
#include <shellapi.h>
// clang-format on
#include <fcntl.h>
#include <io.h>
#include <process.h>
#ifdef _MSC_VER
#pragma comment(lib, "shell32.lib")
#endif
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace platform {

#ifdef _WIN32

static std::wstring toWide(const std::string& text)
{
    const int size = MultiByteToWideChar(CP_UTF8, 0, text.data(), (int)text.size(), nullptr, 0);
    std::wstring wide((size_t)size, L'\0');
    if (size > 0)
        MultiByteToWideChar(CP_UTF8, 0, text.data(), (int)text.size(), &wide[0], size);
    return wide;
}

static std::string toUtf8(const wchar_t* text)
{
    // The size includes the terminating zero, because the length of the input is given as -1.
    const int size = WideCharToMultiByte(CP_UTF8, 0, text, -1, nullptr, 0, nullptr, nullptr);
    if (size <= 1)
        return std::string();
    std::string narrow((size_t)size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text, -1, &narrow[0], size, nullptr, nullptr);
    narrow.resize((size_t)size - 1);
    return narrow;
}

void setUp()
{
    _setmode(_fileno(stdout), _O_BINARY);
    // A crash must end the process, not leave it waiting behind a dialog of Windows.
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
}

std::vector<std::string> arguments(int, char**)
{
    std::vector<std::string> result;
    int count = 0;
    wchar_t** wide = CommandLineToArgvW(GetCommandLineW(), &count);
    if (nullptr == wide)
        return result;
    for (int i = 1; i < count; ++i)
        result.push_back(toUtf8(wide[i]));
    LocalFree(wide);
    return result;
}

std::FILE* openFile(const std::string& path, const char* mode)
{
    return _wfopen(toWide(path).c_str(), toWide(mode).c_str());
}

bool isDirectory(const std::string& path)
{
    const DWORD attributes = GetFileAttributesW(toWide(path).c_str());
    return INVALID_FILE_ATTRIBUTES != attributes && 0 != (attributes & FILE_ATTRIBUTE_DIRECTORY);
}

bool sameFile(const std::string& first, const std::string& second)
{
    if (first == second)
        return true;
    const std::wstring names[2] = { toWide(first), toWide(second) };
    BY_HANDLE_FILE_INFORMATION info[2];
    for (int i = 0; i < 2; ++i) {
        const HANDLE file = CreateFileW(names[i].c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, nullptr);
        if (INVALID_HANDLE_VALUE == file)
            return false; // one of them does not exist, and the texts differ
        const BOOL known = GetFileInformationByHandle(file, &info[i]);
        CloseHandle(file);
        if (!known)
            return false;
    }
    return info[0].dwVolumeSerialNumber == info[1].dwVolumeSerialNumber && info[0].nFileIndexHigh == info[1].nFileIndexHigh
        && info[0].nFileIndexLow == info[1].nFileIndexLow;
}

bool replaceFile(const std::string& from, const std::string& to)
{
    return 0 != MoveFileExW(toWide(from).c_str(), toWide(to).c_str(), MOVEFILE_REPLACE_EXISTING);
}

void removeFile(const std::string& path)
{
    DeleteFileW(toWide(path).c_str());
}

long long processId()
{
    return _getpid();
}

#else

void setUp()
{
#ifdef __APPLE__
    setenv("VECLIB_MAXIMUM_THREADS", "1", 1); // with more threads Accelerate gives different results from run to run
#endif
}

std::vector<std::string> arguments(int argc, char** argv)
{
    return argc > 1 ? std::vector<std::string>(argv + 1, argv + argc) : std::vector<std::string>();
}

std::FILE* openFile(const std::string& path, const char* mode)
{
    return std::fopen(path.c_str(), mode);
}

bool isDirectory(const std::string& path)
{
    struct stat info;
    return 0 == stat(path.c_str(), &info) && S_ISDIR(info.st_mode);
}

bool sameFile(const std::string& first, const std::string& second)
{
    if (first == second)
        return true;
    struct stat a, b;
    if (0 != stat(first.c_str(), &a) || 0 != stat(second.c_str(), &b))
        return false; // one of them does not exist, and the texts differ
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

bool replaceFile(const std::string& from, const std::string& to)
{
    return 0 == std::rename(from.c_str(), to.c_str());
}

void removeFile(const std::string& path)
{
    unlink(path.c_str());
}

long long processId()
{
    return getpid();
}

#endif

void writeLine(const std::string& line)
{
    const std::string text = line + "\n";
    // On POSIX the default action of SIGPIPE usually ends the process before this check does.
    if (text.size() != std::fwrite(text.data(), 1, text.size(), stdout) || 0 != std::fflush(stdout))
        _exit(4);
}

}
