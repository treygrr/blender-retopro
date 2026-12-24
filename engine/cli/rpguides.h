// SPDX-License-Identifier: MIT
// The .rpguides file of ENGINE_CONTRACT section 5.
#pragma once
#include "vecmath.h"

#include <cstdint>
#include <vector>

enum StrokeType : uint32_t {
    StrokeFlow = 0,
    StrokeLoop = 1,
    StrokeDensity = 2,
    StrokeSeam = 3 // addon-only; skipped with the warning `seam_ignored`
};

// One record of the file, in world units.
struct GuideRecord {
    uint32_t id = 0;
    StrokeType type = StrokeFlow;
    bool closed = false, radiusInEdges = false, mirrored = false;
    double strength = 1.0; // clamped to 0..1
    double radius = 0.0; // as written: world units, or quad edges with radiusInEdges; 0 is automatic
    double sizeMultiplier = 1.0; // clamped to 0.25..2
    std::vector<Vec3> points;
    std::vector<Vec3> normals; // same size; the zero vector means unknown
};

// Throws `bad_guides` for every reject rule of the contract.
std::vector<GuideRecord> parseGuides(const std::vector<unsigned char>& bytes);

const char* strokeTypeName(StrokeType type); // "flow", "loop", "density", "seam"
