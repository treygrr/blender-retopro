// SPDX-License-Identifier: MIT
#include "events.h"
#include "platform.h"

#include <chrono>
#include <cstdio>
#include <retopro/core_api.h>

namespace events {

static std::vector<std::pair<std::string, std::string>> s_warnings;

// Messages are shown to the user as they are: at most 60 characters.
static std::string shortText(const std::string& text)
{
    const size_t limit = 60;
    size_t characters = 0, i = 0, cut = 0;
    while (i < text.size()) {
        if (characters == limit - 3)
            cut = i;
        if (++characters > limit)
            return text.substr(0, cut) + "...";
        for (++i; i < text.size() && 0x80 == ((unsigned char)text[i] & 0xC0); ++i) { }
    }
    return text;
}

static std::string identity()
{
    std::vector<std::string> names;
    for (const auto& name : capabilities())
        names.push_back(json::quote(name));
    return "\"tool\":" + json::quote(kToolName) + ",\"version\":" + json::quote(kToolVersion)
        + ",\"protocol\":" + std::to_string(kProtocol) + ",\"capabilities\":" + json::array(names)
        + ",\"core\":" + json::quote(kCoreName);
}

std::vector<std::string> capabilities()
{
    // ARCHITECTURE section 10.5: the guide kinds and the opening switch follow the core. Symmetry is listed only when
    // the core protects the cut; without that the wrapper still cuts and mirrors, and falls back when the join fails.
    const unsigned core = retopro::CoreSession::capabilities();
    std::vector<std::string> names;
    if (0 != (core & retopro::CapFlow))
        names.push_back("flow");
    if (0 != (core & retopro::CapLoop))
        names.push_back("loop");
    if (0 != (core & retopro::CapDensity))
        names.push_back("density");
    if (0 != (core & retopro::CapKeepOpenings))
        names.push_back("keep_openings");
    if (0 != (core & retopro::CapCutPlane))
        names.push_back("symmetry");
    names.push_back("fit");
    return names;
}

void version()
{
    platform::writeLine("{" + identity() + "}");
}

void start()
{
    platform::writeLine("{\"event\":\"start\"," + identity() + ",\"pid\":" + std::to_string(platform::processId()) + "}");
}

void progress(double fraction, const std::string& message)
{
    using Clock = std::chrono::steady_clock;
    static double s_fraction = 0.0;
    static std::string s_message;
    static Clock::time_point s_last;
    if (fraction > s_fraction)
        s_fraction = fraction < 1.0 ? fraction : 1.0;
    const auto now = Clock::now();
    if (message == s_message && now - s_last < std::chrono::milliseconds(50))
        return;
    s_message = message;
    s_last = now;
    char value[16];
    std::snprintf(value, sizeof value, "%.4f", s_fraction);
    platform::writeLine(std::string("{\"event\":\"progress\",\"progress\":") + value + ",\"message\":" + json::quote(shortText(message)) + "}");
}

void warning(const std::string& code, const std::string& message)
{
    s_warnings.push_back({ code, shortText(message) });
    platform::writeLine("{\"event\":\"warning\",\"code\":" + json::quote(code) + ",\"message\":" + json::quote(s_warnings.back().second) + "}");
}

void error(const EngineError& error)
{
    platform::writeLine("{\"event\":\"error\",\"code\":" + json::quote(error.code) + ",\"exit\":" + std::to_string((int)error.exit)
        + ",\"message\":" + json::quote(shortText(error.what())) + "}");
}

void done(const std::string& status)
{
    platform::writeLine("{\"event\":\"done\",\"progress\":1.0,\"message\":\"Done\",\"status\":" + json::quote(status) + "}");
}

const std::vector<std::pair<std::string, std::string>>& warnings()
{
    return s_warnings;
}

}
