// SPDX-License-Identifier: MIT
// The stdout protocol of ENGINE_CONTRACT section 6 and the error type.
#pragma once
#include "json_writer.h"

#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

constexpr const char* kToolName = "retopro-engine"; // the same for both cores: readers tell them apart by `core`
constexpr const char* kToolVersion = "0.1.0";
constexpr int kProtocol = 1;

// Which guides core this build is linked with (ENGINE_CONTRACT section 6.1): "organic" (engine/), "hard" (engine/hard)
// or "custom" (any other core root, such as an archive in engine/variants). engine/CMakeLists.txt defines it.
#ifndef RETOPRO_CORE_NAME
#define RETOPRO_CORE_NAME "custom"
#endif
constexpr const char* kCoreName = RETOPRO_CORE_NAME;

// Exit codes of ENGINE_CONTRACT section 8.
enum ExitCode {
    ExitOk = 0,
    ExitEmptyResult = 1,
    ExitUsage = 2,
    ExitBadInput = 3,
    ExitIo = 4,
    ExitIncomplete = 5,
    ExitInternal = 6
};

// An expected failure. main() turns it into the `error` event and the exit code. `message` is shown to the user.
struct EngineError : std::runtime_error {
    EngineError(ExitCode exit, std::string code, const std::string& message)
        : std::runtime_error(message)
        , exit(exit)
        , code(std::move(code))
    {
    }
    ExitCode exit;
    std::string code;
};

namespace events {

// Names in the `capabilities` list of this build: what the linked core can do, plus `fit`.
std::vector<std::string> capabilities();

void version(); // the line of --version
void start();
void progress(double fraction, const std::string& message); // drops steps back and all but about 20 calls per second
void warning(const std::string& code, const std::string& message);
void error(const EngineError& error);
void done(const std::string& status);

// All warnings so far, for the report: {code, message}.
const std::vector<std::pair<std::string, std::string>>& warnings();

}
