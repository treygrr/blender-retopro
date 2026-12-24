// SPDX-License-Identifier: MIT
#include "options.h"
#include "events.h"
#include "platform.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <string>
#include <utility>

static EngineError usage(const std::string& message)
{
    return EngineError(ExitUsage, "usage", message);
}

// The process never calls setlocale(), so strtod always expects a decimal point.
static double parseNumber(const std::string& option, const std::string& text)
{
    char* end = nullptr;
    const double value = std::strtod(text.c_str(), &end);
    const bool plain = std::string::npos == text.find_first_not_of("0123456789+-.eE");
    if (text.empty() || !plain || end != text.c_str() + text.size() || !std::isfinite(value))
        throw usage("Not a number for " + option);
    return value;
}

static double parseNumber(const std::string& option, const std::string& text, double low, double high)
{
    const double value = parseNumber(option, text);
    if (value < low || value > high)
        throw usage("Value out of range for " + option);
    return value;
}

static size_t parseInteger(const std::string& option, const std::string& text, double low, double high)
{
    if (text.empty() || std::string::npos != text.find_first_not_of("0123456789"))
        throw usage("Not a whole number for " + option);
    return (size_t)parseNumber(option, text, low, high);
}

static std::array<double, 4> parsePlane(const std::string& option, const std::string& text)
{
    std::array<double, 4> plane {};
    size_t begin = 0;
    for (size_t i = 0; i < 4; ++i) {
        const size_t comma = text.find(',', begin);
        if ((3 == i) != (std::string::npos == comma))
            throw usage(option + " needs nx,ny,nz,d");
        plane[i] = parseNumber(option, text.substr(begin, comma - begin));
        begin = comma + 1;
    }
    const double length = std::sqrt(plane[0] * plane[0] + plane[1] * plane[1] + plane[2] * plane[2]);
    if (std::abs(length - 1.0) > 1e-3)
        throw usage(option + " needs a normal of length 1");
    for (size_t i = 0; i < 3; ++i)
        plane[i] /= length;
    return plane;
}

Options parseOptions(const std::vector<std::string>& arguments)
{
    Options options;
    for (size_t i = 0; i < arguments.size(); i += 2) {
        const std::string& name = arguments[i];
        const std::string value = i + 1 < arguments.size() ? arguments[i + 1] : std::string();
        // Look at the name before the value, so that a typo is reported as an unknown option.
        std::string* path = nullptr;
        double* fraction = nullptr;
        if ("--input" == name)
            path = &options.input;
        else if ("--output" == name)
            path = &options.output;
        else if ("--report" == name)
            path = &options.report;
        else if ("--guides" == name)
            path = &options.guides;
        else if ("--dump-dir" == name)
            path = &options.dumpDir;
        else if ("--measure-only" == name)
            path = &options.measureOnly;
        else if ("--adaptivity" == name)
            fraction = &options.adaptivity;
        else if ("--anisotropy" == name)
            fraction = &options.anisotropy;
        else if ("--guide-strength" == name)
            fraction = &options.guideStrength;
        else if ("--min-coverage" == name)
            fraction = &options.minCoverage;
        else if ("--target-quads" != name && "--sharp-angle" != name && "--keep-openings" != name && "--symmetry-plane" != name
            && "--fit-tolerance" != name && "--fit-iterations" != name && "--threads" != name)
            throw usage("Unknown option " + name);

        if (i + 1 >= arguments.size())
            throw usage("Missing value for " + name);
        if (nullptr != path) {
            if (value.empty())
                throw usage("Empty path for " + name);
            *path = value;
        } else if (nullptr != fraction) {
            *fraction = parseNumber(name, value, 0.0, 1.0);
        } else if ("--target-quads" == name) {
            options.targetQuads = parseInteger(name, value, 50, 1000000);
        } else if ("--sharp-angle" == name) {
            options.sharpAngle = parseNumber(name, value, 0.0, 180.0);
        } else if ("--keep-openings" == name) {
            options.keepOpenings = 1 == parseInteger(name, value, 0, 1);
        } else if ("--symmetry-plane" == name) {
            options.symmetryPlane = parsePlane(name, value);
            options.symmetry = true;
        } else if ("--fit-tolerance" == name) {
            options.fitTolerance = parseNumber(name, value, 0.01, 0.5);
        } else if ("--fit-iterations" == name) {
            options.fitIterations = parseInteger(name, value, 1, 8);
        } else {
            options.threads = parseInteger(name, value, 0, 256);
        }
    }
    if (options.input.empty() || options.output.empty() || options.report.empty())
        throw usage("--input, --output and --report are required");
    if (!options.dumpDir.empty() && !platform::isDirectory(options.dumpDir))
        throw usage("--dump-dir is not an existing folder");
    // A file that is written must not be one that is read: the job would destroy its own input, and a failed run
    // would leave nothing of it. The two results must be two files as well.
    const std::pair<const char*, const std::string*> read[] = { { "--input", &options.input }, { "--guides", &options.guides }, { "--measure-only", &options.measureOnly } };
    // Each result is written under a temporary name first, <path>.part, and that file is written, too.
    const std::string outputPart = options.output + ".part", reportPart = options.report + ".part";
    const std::pair<const char*, const std::string*> written[] = { { "--output", &options.output }, { "--report", &options.report },
        { "--output's .part file", &outputPart }, { "--report's .part file", &reportPart } };
    for (const auto& target : written) {
        for (const auto& source : read) {
            if (!source.second->empty() && platform::sameFile(*target.second, *source.second))
                throw usage(std::string(target.first) + " names the same file as " + source.first);
        }
    }
    if (platform::sameFile(options.output, options.report))
        throw usage("--output names the same file as --report");
    for (size_t i = 0; i < 4; ++i) {
        for (size_t k = std::max<size_t>(i + 1, 2); k < 4; ++k) {
            if (platform::sameFile(*written[i].second, *written[k].second))
                throw usage("--output and --report would write the same file");
        }
    }
    return options;
}
