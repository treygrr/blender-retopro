#ifndef AUTO_REMESHER_GUIDES_H
#define AUTO_REMESHER_GUIDES_H
#include <AutoRemesher/Vector3>
#include <cstddef>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>
namespace AutoRemesher {
class SurfaceMesh;
struct GuideStroke {
    enum Kind { Flow, Loop };
    Kind kind = Flow;
    std::vector<Vector3> points;
    bool closed = false;
    double weight = 10.0;   // relative to one smoothness edge row (== 1)
    double radius = 0.0;    // world units
};
struct GuideSettings {
    double hardFactor = 0.75;     // faces whose centroid is within hardFactor*averageEdge of a stroke are locked (0 = never)
    bool dampCurvature = true;    // certainty *= 1 - falloff
    bool freezeSimplifier = true; // singularity cancellation may not repaint guided faces
    bool anchorCurl = true;       // curl correction may not rotate guided faces
    double coverBoost = 0.0;      // extra data weight of guided faces in the cover solve
    int loopMode = 2;             // 0 = treat loops as flow, 1 = soft iso-line rows, 2 = embed edges + hard constraint
    double loopWeight = 10.0;     // mode 1 only
    bool curveSmoothing = true;   // extractor keeps vertices on embedded curves
    std::function<double(const Vector3&)> sizing; // edge length multiplier, empty = none
};
struct FaceGuides {
    std::vector<Vector3> direction;
    std::vector<double> weight, falloff;
    std::vector<char> hard;
    bool empty() const { return direction.empty(); }
};
typedef std::set<std::pair<size_t, size_t>> EdgeSet;
inline std::pair<size_t, size_t> edgeKey(size_t a, size_t b) { return a < b ? std::make_pair(a, b) : std::make_pair(b, a); }
void projectGuides(const SurfaceMesh& mesh, const std::vector<GuideStroke>& strokes, const GuideSettings& settings, FaceGuides* out);
// Moves a vertex path of the working mesh onto every Loop stroke; returns the path edges.
EdgeSet embedLoops(std::vector<Vector3>* vertices, const std::vector<std::vector<size_t>>& triangles,
    const std::vector<GuideStroke>& strokes);
struct StrokeSample { size_t face; double b[3]; Vector3 tangent; };
std::vector<StrokeSample> traceStroke(const SurfaceMesh& mesh, const GuideStroke& stroke);
extern bool settingsSmooth; // experiment switch
extern std::map<std::string, std::vector<Vector3>>* debugFields;
}
#endif
