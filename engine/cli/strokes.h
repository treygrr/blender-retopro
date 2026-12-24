// SPDX-License-Identifier: MIT
// Polylines and the stroke filter of ENGINE_CONTRACT section 7.3. The core smooths the strokes it follows with the
// same constants (ARCHITECTURE section 10.3); a change on one side needs the same change on the other.
#pragma once
#include "vecmath.h"

#include <vector>

namespace strokes {

constexpr double kSampleSpacing = 0.25; // of the nominal quad edge
constexpr int kStrongRounds = 2, kStrongPasses = 16; // tangents, and the positions for the flow error
constexpr int kLightRounds = 1, kLightPasses = 6; // positions of loops

// A closed polyline does not repeat its first point.
double length(const std::vector<Vec3>& points, bool closed);

// Evenly spaced points along the polyline: max(2, ceil(length / spacing)) steps. An open line keeps both ends, a
// closed one starts at its first point. Fewer than two input points come back unchanged.
std::vector<Vec3> resample(const std::vector<Vec3>& points, bool closed, double spacing);

// `rounds` times: resample at h / 4, then `passes` passes of the binomial filter [1/4, 1/2, 1/4]. Closed lines wrap
// around, the ends of open lines stay fixed, and a line of fewer than 5 samples is left as it is.
std::vector<Vec3> lowPass(const std::vector<Vec3>& points, bool closed, double h, int rounds, int passes);

// Unit tangents by central differences; the ends of an open line use one-sided ones. Zero where points coincide.
std::vector<Vec3> tangents(const std::vector<Vec3>& points, bool closed);

// Arc length of every point divided by the whole length: 0 for the first point. For a closed line the last value
// is below 1. All zero when the line has no length.
std::vector<double> arcParameters(const std::vector<Vec3>& points, bool closed);

// Linear interpolation of `values`, one per point, at arc parameter `u` in 0..1. Not normalised.
Vec3 valueAt(const std::vector<Vec3>& values, const std::vector<double>& parameters, bool closed, double u);

}
