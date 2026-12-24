// SPDX-License-Identifier: MIT
#include "fit.h"

#include <algorithm>
#include <cmath>
#include <utility>

FitOutcome fitCount(const FitSettings& settings, const FitCallbacks& callbacks)
{
    FitOutcome outcome;
    const double wanted = (double)settings.target;
    const size_t iterations = settings.target > kLargeTarget ? std::min<size_t>(settings.iterations, 2) : settings.iterations;
    double triangles = (double)settings.triangleTarget, scaling = kFirstScaling;
    size_t rebuilds = 0, flawRetries = 0;
    double flawScaling = 0.0, flawStep = 1.0; // the first hit that had a flaw, and the step that was tried beside it
    bool bestCovered = false, bestClean = false, bestHit = false, secondChance = false;
    double bestMiss = 0.0;
    size_t bestFlaws = 0, bestFlawSize = 0;
    // The solves on the current working mesh that lie nearest to the target from either side: `finer` gave too many
    // faces, `coarser` too few. 0: none yet. Scalings of different working meshes cannot be compared.
    double finer = 0.0, coarser = 0.0;
    // That pair says something only while a larger scaling never gave more faces than a smaller one on this working
    // mesh. Where the count goes up and down (sharp edges that are kept at one scaling and not at the next), the plain
    // step is all there is. [Hard core of round one, bracket of tests/stress/hard_surface.py at 500: 695 faces at
    // 0.88, 934 at 1.04, 219 at 1.42, 447 at 0.94; half way between 1.04 and 1.42 the fit ended at 695.]
    std::vector<std::pair<double, size_t>> seen;
    bool ordered = true;
    const auto rebuild = [&](double newTriangles, double newScaling) {
        triangles = std::max(8.0, newTriangles);
        scaling = newScaling;
        ++rebuilds;
        finer = coarser = 0.0;
        seen.clear();
        ordered = true;
        callbacks.rebuild((size_t)std::llround(triangles));
    };
    callbacks.rebuild((size_t)std::llround(triangles));

    for (size_t i = 1; i <= iterations; ++i) {
        const FitEvaluation result = callbacks.solve(scaling);
        outcome.solves.push_back({ result.workingTriangles, scaling, result.faces });
        const double faces = (double)result.faces;
        const bool covered = result.coverage >= settings.minCoverage;
        const double off = result.faces > 0 ? std::abs(faces / wanted - 1.0) : 0.0;
        const bool hit = result.faces > 0 && off <= settings.tolerance;
        if (result.faces > 0) {
            for (const auto& earlier : seen)
                if ((earlier.first < scaling && earlier.second < result.faces) || (earlier.first > scaling && earlier.second > result.faces))
                    ordered = false;
            seen.push_back({ scaling, result.faces });
            if (faces > wanted)
                finer = std::max(finer, scaling);
            else if (faces < wanted)
                coarser = coarser > 0.0 ? std::min(coarser, scaling) : scaling;
        }
        if (result.faces > 0 && result.usable) {
            // Candidates that cover the source come first; then those without a flaw whose count needs no warning
            // (a hole is worse than a count that is 10% off, but no better than one that is far off); then the
            // nearest count. Of two with the right count and a flaw the later is a solve beside the first that
            // was made to lose the flaw: it is taken only when it has fewer, or as many and smaller ones. [Stairs of
            // the stress corpus, 5000: 5127 faces with one hole of 13 edges, beside it 5005 with one of 17; with
            // strokes 3 holes and 5. Organic core, thin plate at 80 degrees and 4000: one hole of 136 edges, beside
            // it one of 64.]
            const double miss = std::abs(std::log(faces / wanted));
            const bool clean = 0 == result.flaws && off <= settings.countLimit;
            bool better = !outcome.found;
            if (outcome.found) {
                if (covered != bestCovered)
                    better = covered;
                else if (clean != bestClean)
                    better = clean;
                else if (hit && bestHit && (result.flaws > 0 || bestFlaws > 0))
                    better = result.flaws != bestFlaws ? result.flaws < bestFlaws : result.flawSize < bestFlawSize;
                else
                    better = miss < bestMiss;
            }
            if (better) {
                outcome.found = true;
                outcome.faces = result.faces;
                outcome.coverage = result.coverage;
                bestCovered = covered;
                bestClean = clean;
                bestHit = hit;
                bestFlaws = result.flaws;
                bestFlawSize = result.flawSize;
                bestMiss = miss;
                callbacks.keep();
            }
        } else if (!result.usable && !outcome.found && settings.stopWhenUnusable) {
            // One more solve at another scaling when the caller says that this may help, and then no more.
            if (!result.worthAnother || secondChance || i == iterations || 0 == result.faces)
                break;
            secondChance = true;
            if (off <= settings.tolerance) {
                // The count was right, so the next step of the fit would be the same solve again: a little towards
                // the target and past it instead.
                scaling *= faces >= wanted ? kSecondChanceCoarser : kSecondChanceFiner;
                continue;
            }
        }
        if (hit && covered && result.usable && (0 == result.flaws || !result.flawsMayPass))
            break;
        if (i == iterations)
            break; // before changing the scaling or rebuilding for nothing
        if (hit && covered && result.usable) {
            // The right count, but the result has a flaw that another scaling may not have: a hole that the
            // extraction left on a thin part comes and goes with the scaling. So one more solve beside this one, 3%
            // towards the target and past it as above, and the better of the two is kept. [Organic core, 63
            // symmetric runs of two heads and a cape with strokes at 4000 to 6000: holes in 5 runs without this,
            // in 1 or 2 with it; a second solve of this kind closed none that the first had left.]
            // When that one has the flaw too, the last try lies on the other side of the first: the same step back
            // from the second would only repeat the first. [Hard core, thin plate with the Hard Surface preset at
            // the addon's default of 5000 quads: 4829 faces with a hole of 78 edges, beside it 5206 with a hole.]
            if (flawRetries == kFlawRetries)
                break;
            if (0 == flawRetries) {
                flawScaling = scaling;
                flawStep = faces >= wanted ? kSecondChanceCoarser : kSecondChanceFiner;
                scaling = flawScaling * flawStep;
            } else {
                scaling = flawScaling / flawStep;
            }
            ++flawRetries;
            continue;
        }
        if (hit) {
            // The right count, but parts are missing: a finer working mesh with the same quad size.
            if (2 == rebuilds)
                break;
            rebuild(1.5 * triangles, scaling * std::sqrt(1.5));
            continue;
        }
        double next = scaling * std::min(2.0, std::max(0.5, std::sqrt(faces / wanted)));
        if (ordered && finer > 0.0 && coarser > finer && !(next > finer * kInsideBracket && next * kInsideBracket < coarser)) {
            // Two solves have the target between them, and the step computed from this one leads back to one of
            // them or past it: the count moves in steps here (a cover of few, large cells; a symmetric half), and
            // the fit would go to and fro between the same two results. Half way between them instead.
            // [Hard-surface core, cube with symmetry at 2000: 2400, 1664, 2400, 1664.]
            next = std::sqrt(finer * coarser);
        }
        scaling = next;
        if ((scaling < 0.6 || scaling > 1.6) && rebuilds < 2) {
            const double ratio = kFirstScaling / scaling;
            rebuild(triangles * ratio * ratio, kFirstScaling);
        }
    }
    return outcome;
}
