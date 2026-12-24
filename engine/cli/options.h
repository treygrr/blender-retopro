// SPDX-License-Identifier: MIT
// The command line of ENGINE_CONTRACT section 6.1.
#pragma once
#include <array>
#include <cstddef>
#include <string>
#include <vector>

struct Options {
    std::string input, output, report, guides, dumpDir, measureOnly;
    size_t targetQuads = 5000;
    double adaptivity = 0.5;
    double anisotropy = 0.0;
    double sharpAngle = 90.0;
    double guideStrength = 0.8;
    bool keepOpenings = true;
    bool symmetry = false;
    std::array<double, 4> symmetryPlane {}; // nx, ny, nz, d with a normal of length 1
    double fitTolerance = 0.08;
    size_t fitIterations = 4;
    double minCoverage = 0.9;
    size_t threads = 0;
};

// `arguments` is the command line without the program name. Throws the `usage` error (exit 2).
Options parseOptions(const std::vector<std::string>& arguments);
