// SPDX-License-Identifier: MIT
// The whole run of the engine after the command line is parsed (ARCHITECTURE section 10.5).
#pragma once
#include "events.h"
#include "options.h"

#include <chrono>

// Reads, cleans, remeshes or measures, and writes the output and the report. Emits progress, warnings and `done`.
// Returns ExitOk or ExitIncomplete; every failure is an EngineError.
ExitCode runPipeline(const Options& options, std::chrono::steady_clock::time_point started);
