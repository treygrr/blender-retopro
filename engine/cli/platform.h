// SPDX-License-Identifier: MIT
// Everything that differs between macOS, Linux and Windows. All strings are UTF-8.
#pragma once
#include <cstdio>
#include <string>
#include <vector>

namespace platform {

// First statement of main(): environment of the maths library and the mode of stdout.
void setUp();

// The command line without the program name.
std::vector<std::string> arguments(int argc, char** argv);

// fopen() that accepts any path. `mode` is "rb" or "wb".
std::FILE* openFile(const std::string& path, const char* mode);

bool isDirectory(const std::string& path);

// True when both paths name one file: the same text, or two names of a file that exists (links, "..", another case
// on a system that ignores it).
bool sameFile(const std::string& first, const std::string& second);

// Renames `from` to `to`, replacing an existing file.
bool replaceFile(const std::string& from, const std::string& to);

void removeFile(const std::string& path);

long long processId();

// Writes one line to stdout and flushes it. If nobody can read it any more, the process ends here with exit code 4.
void writeLine(const std::string& line);

}
