// SPDX-License-Identifier: MIT
// The little JSON that the engine writes: events on stdout and the report. There is no reader.
#pragma once
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <string>
#include <vector>

namespace json {

// Length of the valid UTF-8 sequence that starts at text[at], or 0.
inline size_t sequenceLength(const std::string& text, size_t at)
{
    const auto byte = [&](size_t i) { return i < text.size() ? (unsigned char)text[i] : 0u; };
    const unsigned first = byte(at);
    if (first < 0x80)
        return 1;
    const size_t length = first >= 0xC2 && first < 0xE0 ? 2 : first >= 0xE0 && first < 0xF0 ? 3 : first >= 0xF0 && first < 0xF5 ? 4 : 0;
    for (size_t i = 1; i < length; ++i) {
        if (0x80 != (byte(at + i) & 0xC0))
            return 0;
    }
    const unsigned second = byte(at + 1);
    if ((0xE0 == first && second < 0xA0) || (0xED == first && second > 0x9F) || (0xF0 == first && second < 0x90) || (0xF4 == first && second > 0x8F))
        return 0; // overlong, surrogate or beyond U+10FFFF
    return length;
}

// With the quotation marks; invalid UTF-8 becomes '?'.
inline std::string quote(const std::string& text)
{
    std::string out = "\"";
    for (size_t i = 0; i < text.size();) {
        const size_t length = sequenceLength(text, i);
        const char c = text[i];
        if (0 == length) {
            out += '?';
            ++i;
            continue;
        }
        if ('"' == c || '\\' == c) {
            out += '\\';
            out += c;
        } else if ((unsigned char)c < 0x20) {
            char escaped[8];
            std::snprintf(escaped, sizeof escaped, "\\u%04x", (unsigned)c);
            out += escaped;
        } else {
            out.append(text, i, length);
        }
        i += length;
    }
    return out + '"';
}

// `null` when not finite: JSON has neither NaN nor Infinity.
inline std::string number(double value)
{
    if (!std::isfinite(value))
        return "null";
    char text[32];
    std::snprintf(text, sizeof text, "%.9g", value);
    return text;
}

// Items are JSON already.
inline std::string array(const std::vector<std::string>& items)
{
    std::string out = "[";
    for (size_t i = 0; i < items.size(); ++i)
        out += (i > 0 ? "," : "") + items[i];
    return out + "]";
}

inline std::string vector3(double x, double y, double z)
{
    return array({ number(x), number(y), number(z) });
}

}

// Builds a JSON object, in the order of the calls, from values that are JSON already.
class JsonObject {
public:
    JsonObject& raw(const char* key, const std::string& value)
    {
        m_text += (m_text.empty() ? "" : ",") + json::quote(key) + ":" + value;
        return *this;
    }
    JsonObject& text(const char* key, const std::string& value) { return raw(key, json::quote(value)); }
    JsonObject& number(const char* key, double value) { return raw(key, json::number(value)); }
    JsonObject& count(const char* key, size_t value) { return raw(key, std::to_string(value)); }
    JsonObject& flag(const char* key, bool value) { return raw(key, value ? "true" : "false"); }
    JsonObject& null(const char* key) { return raw(key, "null"); }
    // A number, or `null` when there is none.
    JsonObject& optional(const char* key, bool present, double value) { return present ? number(key, value) : null(key); }
    std::string str() const { return "{" + m_text + "}"; }

private:
    std::string m_text;
};
