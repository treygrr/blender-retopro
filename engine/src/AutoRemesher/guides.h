/*
 *  Copyright (c) 2026 RetoPro contributors. All rights reserved.
 *
 *  Permission is hereby granted, free of charge, to any person obtaining a copy
 *  of this software and associated documentation files (the "Software"), to deal
 *  in the Software without restriction, including without limitation the rights
 *  to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *  copies of the Software, and to permit persons to whom the Software is
 *  furnished to do so, subject to the following conditions:
 *
 *  The above copyright notice and this permission notice shall be included in all
 *  copies or substantial portions of the Software.
 *
 *  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 *  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 *  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 *  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 *  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 *  OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 *  SOFTWARE.
 */
#ifndef AUTO_REMESHER_GUIDES_H
#define AUTO_REMESHER_GUIDES_H
#include <AutoRemesher/Vector3>
#include <cmath>
#include <cstddef>
#include <memory>
#include <set>
#include <utility>
#include <vector>

// Guide strokes: Flow (the quads follow the stroke), Loop (an edge loop lies on the stroke) and Density (a painted
// area with its own quad size). Ported from prototypes/framefield-guidance; ARCHITECTURE sections 10.3 and 10.4
// give the rules and the reasons.

namespace AutoRemesher {

class SurfaceMesh;

// One stroke as the caller gives it, in the units of the mesh.
struct GuideStroke {
    enum Kind { Flow,
        Loop,
        Density };
    Kind kind = Flow;
    bool closed = false;           // a closed stroke does not repeat its first point
    double strength = 1.0;         // 0..1; 0 switches the stroke off
    double radius = 0.0;           // influence radius
    double sizeMultiplier = 1.0;   // Density only: wanted edge length relative to the unpainted surface
    std::vector<Vector3> points;
    std::vector<Vector3> normals;  // as many as points, or none; a zero vector means unknown
};

// Lengths are in edges of the working mesh. The stroke filter is the one of ENGINE_CONTRACT section 7.3: the
// wrapper measures against a copy filtered in the same way, so a change here needs the same change there.
namespace GuideConstants {
    const double filterSpacing = 0.25; // resampling step of one filter round
    const int strongRounds = 2, strongPasses = 16; // all tangents, and the positions of Flow strokes
    const int lightRounds = 1, lightPasses = 6; // positions of Loop strokes: the strong filter shrinks small loops
    const double flowSpacing = 0.5; // distance between the samples that carry direction rows
    const double loopSpacing = 0.1; // distance between the samples that an edge path is snapped to
    const double offSurface = 2.0; // a sample farther than this from every accepted face is dropped
    const double freezeInfluence = 0.25; // faces above it are frozen in the singularity simplifier
    const double loopBand = 1.2; // only vertices this close to a Loop stroke may carry its edge path
    const double loopWayPoints = 4.0; // distance between the way points of an edge path
    const double boundaryEnd = 0.6; // an open Loop stroke that ends this close to a boundary ends on it
    // A part of a Loop stroke that runs along an open rim, or along an edge path that an earlier stroke got, is
    // served already: the rim is an integer line of the cover anyway, and so is the path. It gets no path of its own.
    const double loopServedRim = 0.5; // this close to the rim ...
    // The rim is taken smoothed: its mean line over this much to either side, and its direction over the same
    // stretch. A jagged rim (faces deleted from a mesh: an eye socket cut into a sculpt) has edges that point up to
    // 60 degrees away from the opening's outline and lie up to half a tooth beside it, so a ring on that outline
    // was served in pieces only and got edge paths in between. What the rim itself leaves of its mean line is added
    // to the distance above, up to loopRimRough.
    const double loopRimSmooth = 1.5;
    const double loopRimRough = 1.0;
    const double loopServedPath = 0.75; // ... or to an earlier path ...
    const double loopServedDegrees = 30.0; // ... and within this angle of its direction
    const double loopServedLeast = 2.0; // a shorter stretch along a rim or path does not count: the stroke only touches it
    const double loopLeastRun = 4.0; // what is left of a stroke between two served parts gets a path when it is this long
    const double sizeChange = 0.02; // a face is frozen when the log size of its vertices differs by more
}

// Weight of a direction row of a face with influence 1, relative to one smoothness row (which is 1).
// guideStrength 0.8 gives 9.6; the study tested 10.
inline double guideRowWeight(double guideStrength)
{
    return 0.1 * std::pow(300.0, guideStrength);
}

// Extra data weight of a face with influence 1 in the quad cover solve. 0.8 gives 3, 1.0 gives 10.
inline double guideCoverBoost(double guideStrength)
{
    return 10.0 * std::pow(guideStrength, 5.4);
}

// A Flow or Loop stroke after filtering, or the part of one that lies on one island.
struct GuideCurve {
    GuideStroke::Kind kind = GuideStroke::Flow;
    bool closed = false;
    double strength = 1.0;
    double radius = 0.0;
    std::vector<Vector3> points;   // evenly spaced. Flow: strong filter. Loop: light filter
    std::vector<Vector3> tangents; // unit length, of the strong filter at the same normalised arc length
    std::vector<size_t> faces;     // per point, the nearest accepted face of the island
};

// What the strokes ask of each face of an island.
struct FaceGuides {
    std::vector<Vector3> direction; // unit vector in the plane of the face; zero when nothing guides it
    std::vector<double> magnitude;  // length of the sum of the strokes' 4-RoSy vectors, each strength * falloff.
                                    // Strokes that disagree cancel, so a conflict lowers its own weight
    std::vector<double> influence;  // largest strength * falloff of any stroke, 0..1
    bool empty() const { return direction.empty(); }
};

typedef std::set<std::pair<size_t, size_t>> EdgeSet;

inline std::pair<size_t, size_t> edgeKey(size_t a, size_t b)
{
    return a < b ? std::make_pair(a, b) : std::make_pair(b, a);
}

// Everything the solver needs to know about the guides of one island. Made once per working mesh.
struct IslandGuides {
    std::vector<Vector3> vertices; // the island's vertices with every Loop stroke embedded; empty when none is
    EdgeSet hardEdges;             // the embedded edge paths, as vertex pairs
    std::vector<std::pair<Vector3, Vector3>> heldCurves; // the same edges as segments, for the extractor
    std::vector<std::pair<Vector3, Vector3>> heldTargets; // the strokes of those paths, sample to sample: an edge
                                   // of the working mesh is as long as a quad edge, so the path cuts the corners
                                   // of a tight stroke, and the vertices of the result belong on the stroke itself
    FaceGuides faces;              // empty when no face is guided
    bool empty() const { return hardEdges.empty() && faces.empty(); }
};

struct IslandMesh {
    const std::vector<Vector3>* vertices;
    const std::vector<std::vector<size_t>>* triangles;
};

// One round: resample evenly at filterSpacing * h, then `passes` passes of the binomial filter [1/4, 1/2, 1/4].
// Closed strokes wrap around, the end points of open strokes stay where they are, and a stroke with fewer than
// five samples is left as it is. Normals are carried along; pass an empty vector when there are none.
void filterStroke(std::vector<Vector3>* points, std::vector<Vector3>* normals, bool closed,
    double h, int rounds, int passes);

// Samples at equal distances along the stroke: `intervals + 1` for an open stroke, `intervals` for a closed one.
// Nothing when the stroke has no length.
void resampleStroke(const std::vector<Vector3>& points, const std::vector<Vector3>& normals, bool closed,
    size_t intervals, std::vector<Vector3>* outPoints, std::vector<Vector3>* outNormals);

// The number of intervals that gives a spacing of at most `spacing`.
size_t strokeIntervals(const std::vector<Vector3>& points, bool closed, double spacing);

// Filters every Flow and Loop stroke and gives each sample to the island with the nearest accepted face: a face
// whose normal opposes the sample's normal is not accepted. A stroke is cut where the island changes, so that a
// stroke on an eyelid does not grab the eyeball. `h` is the average edge of the working mesh.
std::vector<std::vector<GuideCurve>> assignGuideCurves(const std::vector<GuideStroke>& strokes,
    const std::vector<IslandMesh>& islands, double h);

// Embeds the Loop curves as edge paths and projects all curves onto the faces.
void prepareIslandGuides(const std::vector<Vector3>& vertices,
    const std::vector<std::vector<size_t>>& triangles,
    const std::vector<GuideCurve>& curves, IslandGuides* guides);

// The painted size of ARCHITECTURE section 10.4.
class SizeField {
public:
    explicit SizeField(const std::vector<GuideStroke>& strokes);
    bool empty() const { return m_strokes.empty(); }
    // Natural logarithm of the edge length multiplier at a surface point. Parts of a stroke whose normal opposes
    // `normal` are skipped; a zero normal skips nothing.
    double logSize(const Vector3& point, const Vector3& normal) const;

private:
    struct Stroke {
        double radius = 0.0;
        double logMultiplier = 0.0; // strength * ln(multiplier)
        std::vector<Vector3> points, normals;
        Vector3 lower, upper;       // bounding box, grown by the reach of the stroke
    };
    std::vector<Stroke> m_strokes;
};

// Nearest triangle of a mesh, by the box tree of the isotropic remesher.
class TriangleSearch {
public:
    TriangleSearch(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles);
    ~TriangleSearch();
    TriangleSearch(const TriangleSearch&) = delete;
    TriangleSearch& operator=(const TriangleSearch&) = delete;
    // The face nearest to `point` among those within `reach` whose normal does not oppose `normal`; a zero normal
    // accepts every face. False when there is none.
    bool nearest(const Vector3& point, const Vector3& normal, double reach,
        size_t* face, double* distance) const;
    // Distance from `point` to the bounding box of the mesh; 0 inside.
    double boxDistance(const Vector3& point) const;

private:
    struct Data;
    std::unique_ptr<Data> m_data;
};

// Closest point on a set of segments, by a grid.
class SegmentSearch {
public:
    SegmentSearch(const std::vector<std::pair<Vector3, Vector3>>& segments, double cellSize);
    ~SegmentSearch();
    SegmentSearch(const SegmentSearch&) = delete;
    SegmentSearch& operator=(const SegmentSearch&) = delete;
    bool empty() const;
    // False when no segment is within `reach`. Of two segments at the same distance the one with the lower index
    // is reported. The pointers may be null.
    bool closest(const Vector3& point, double reach, Vector3* closestPoint, double* distance,
        size_t* segment = nullptr) const;

private:
    struct Data;
    std::unique_ptr<Data> m_data;
};

}

#endif
