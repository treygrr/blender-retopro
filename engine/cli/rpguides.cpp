// SPDX-License-Identifier: MIT
#include "rpguides.h"
#include "events.h"
#include "rpmesh.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <string>

std::vector<GuideRecord> parseGuides(const std::vector<unsigned char>& bytes)
{
    const auto require = [](bool condition, const char* problem) {
        if (!condition)
            throw EngineError(ExitBadInput, "bad_guides", std::string("The guides file is damaged: ") + problem);
    };
    const unsigned char* data = bytes.data();
    require(bytes.size() >= 4 && 0 == std::memcmp(data, "RPGF", 4), "wrong file type");
    require(bytes.size() >= 32, "too short");
    require(1 == loadU32(data + 4), "unknown version");
    const uint64_t headerSize = loadU32(data + 12), strokeCount = loadU32(data + 16), pointCount = loadU32(data + 20),
                   recordSize = loadU32(data + 24);
    require(headerSize >= 32, "bad header size");
    require(recordSize >= 48, "bad record size");
    require(bytes.size() >= headerSize && strokeCount <= (bytes.size() - headerSize) / recordSize, "too short");
    const uint64_t pointsAt = headerSize + strokeCount * recordSize;
    require((bytes.size() - pointsAt) / 24 >= pointCount, "too short");
    const unsigned char* positions = data + pointsAt;
    const unsigned char* normals = positions + 12 * pointCount;

    // Every point of the file is checked, also one that no stroke uses.
    for (uint64_t i = 0; i < 6 * pointCount; ++i)
        require(std::isfinite(loadF32(positions + 4 * i)), "bad number");

    const auto vector = [](const unsigned char* p) { return Vec3(loadF32(p), loadF32(p + 4), loadF32(p + 8)); };
    std::vector<GuideRecord> records;
    records.reserve(strokeCount);
    for (uint64_t i = 0; i < strokeCount; ++i) {
        const unsigned char* raw = data + headerSize + i * recordSize;
        GuideRecord record;
        record.id = loadU32(raw);
        const uint32_t type = loadU32(raw + 4), flags = loadU32(raw + 8);
        const float strength = loadF32(raw + 12), radius = loadF32(raw + 16), sizeMultiplier = loadF32(raw + 20);
        const uint64_t firstPoint = loadU32(raw + 24), points = loadU32(raw + 28);
        require(type <= 3, "unknown stroke type");
        record.type = (StrokeType)type;
        record.closed = 0 != (flags & 1);
        record.radiusInEdges = 0 != (flags & 2);
        record.mirrored = 0 != (flags & 4);
        require(std::isfinite(strength) && std::isfinite(radius) && std::isfinite(sizeMultiplier), "bad number");
        require(radius >= 0.0f && (StrokeDensity != record.type || radius > 0.0f), "bad radius");
        require(points >= (record.closed ? 4u : 2u), "stroke with too few points");
        require(firstPoint + points <= pointCount, "bad point range");
        record.strength = std::min(1.0, std::max(0.0, (double)strength));
        record.radius = radius;
        record.sizeMultiplier = std::min(2.0, std::max(0.25, (double)sizeMultiplier));
        record.points.reserve(points);
        record.normals.reserve(points);
        for (uint64_t k = firstPoint; k < firstPoint + points; ++k) {
            record.points.push_back(vector(positions + 12 * k));
            record.normals.push_back(vector(normals + 12 * k));
        }
        records.push_back(std::move(record));
    }
    return records;
}

const char* strokeTypeName(StrokeType type)
{
    static const char* const names[] = { "flow", "loop", "density", "seam" };
    return names[type <= StrokeSeam ? type : StrokeSeam];
}
