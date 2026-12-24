// SPDX-License-Identifier: MIT
// Count fitting (ARCHITECTURE section 10.5): solve again with another scaling until the number of faces is right.
// It lives in the wrapper because only the wrapper sees the count after polygon splitting and mirroring. Nothing here
// depends on time, so the same input always takes the same steps.
#pragma once
#include <cstddef>
#include <functional>
#include <vector>

struct FitSettings {
    size_t target = 0; // N, faces of the final mesh
    size_t triangleTarget = 0; // T of the first working mesh: 2 N, or N for half a mesh
    double tolerance = 0.08;
    size_t iterations = 4;
    double minCoverage = 0.9;
    double countLimit = 0.15; // a count farther off than this is a defect of its own (count_off_target)
    // Give up when a solve is unusable and nothing usable came before it. A solve that is `worthAnother` gets one
    // more solve first, once per fit.
    bool stopWhenUnusable = false;
};

struct FitEvaluation {
    size_t faces = 0; // of the final mesh; 0 when the solve produced nothing
    double coverage = 0.0;
    size_t workingTriangles = 0;
    bool usable = true; // false: this solve cannot be the result, whatever its count
    bool worthAnother = false; // with `usable` false: a solve at another scaling may be usable
    // Defects that come and go with the scaling: openings that the source does not have, islands whose sharp edges
    // the core gave up. A solve without them is preferred, and a hit that has them is tried again beside it.
    size_t flaws = 0;
    size_t flawSize = 0; // how large they are together (boundary edges of the result): decides between equal numbers
    bool flawsMayPass = false; // with `flaws`: another scaling may not have them (holes do come and go, lost edges stay)
};

struct FitSolve {
    size_t workingTriangles = 0;
    double scaling = 0.0;
    size_t faces = 0;
};

struct FitCallbacks {
    std::function<void(size_t triangleTarget)> rebuild; // a new working mesh is wanted for the next solve
    std::function<FitEvaluation(double scaling)> solve;
    std::function<void()> keep; // the solve that just returned is the best so far
};

struct FitOutcome {
    bool found = false;
    size_t faces = 0;
    double coverage = 0.0;
    std::vector<FitSolve> solves;
};

constexpr double kFirstScaling = 0.88; // at 1.0 the core returns about three quarters of the requested faces
constexpr size_t kLargeTarget = 50000; // above this at most two solves
constexpr double kSecondChanceFiner = 0.97, kSecondChanceCoarser = 1.03; // see fitCount: about 6% more or fewer faces
constexpr size_t kFlawRetries = 2; // solves beside a hit that has flaws, per fit: one on each side of it
constexpr double kInsideBracket = 1.005; // an extrapolated scaling closer than this to an end of the bracket is that end

FitOutcome fitCount(const FitSettings& settings, const FitCallbacks& callbacks);
