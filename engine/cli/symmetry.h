// SPDX-License-Identifier: MIT
// Symmetry by half a mesh (ENGINE_CONTRACT section 11): cut the input and the strokes at the plane, and mirror what
// the core made of the kept half. Everything here is in world units.
#pragma once
#include "measure.h"
#include "rpguides.h"
#include "rpmesh.h"

#include <string>
#include <vector>

namespace symmetry {

// --- the input ---------------------------------------------------------------------------------------------------------

struct HalfMesh {
    TriMesh mesh; // the side n.p >= d; the cut runs along shared vertices that lie exactly on the plane
    // Middles of the cut edges, one list per connected piece of the cut. The join is accepted only when the result
    // is open along each of them.
    std::vector<std::vector<Vec3>> cutLoops;
};

// Moves vertices closer to the plane than `snap`, or than a tenth of their shortest edge, onto it and clips the
// triangles there.
HalfMesh cutMesh(const TriMesh& mesh, const Plane& plane, double snap);

// Boundary edges of `mesh` that come closer to the plane than `reach`, as pairs of end points.
std::vector<Vec3> openingsAtPlane(const CleanedMesh& mesh, const Plane& plane, double reach, double snap);

// True when a boundary edge of the input crosses or touches the plane.
bool openingCrossesPlane(const CleanedMesh& mesh, const Plane& plane, double snap);

// --- strokes -----------------------------------------------------------------------------------------------------------

enum class StrokeSide {
    Kept, // wholly on the kept side: one piece, unchanged
    Cut, // crosses the plane: the parts on the kept side, open, with their cut ends exactly on the plane
    CentreLine, // FLOW or LOOP wholly within one quad edge of the plane: not cut and not given to the core
    OtherSide, // nothing on the kept side, or single points that touch the plane
    TooShort // crosses, but every part on the kept side is shorter than one quad edge
};

StrokeSide cutStroke(const GuideRecord& record, const Plane& plane, double quadEdge, std::vector<StrokePiece>* pieces);

// --- the result --------------------------------------------------------------------------------------------------------

struct JoinInput {
    const Mesh* half = nullptr; // what the core made of the half, faces of three or four corners
    Plane plane;
    double workingEdge = 0.0; // average edge of the working mesh
    const std::vector<std::vector<Vec3>>* cutLoops = nullptr; // of the half input
    const std::vector<Vec3>* openings = nullptr; // from openingsAtPlane()
};

struct JoinResult {
    Mesh mesh;
    bool accepted = false;
    std::string reason; // for the log when it is not accepted
};

// Moves the vertices of boundary loops on the cut onto the plane, mirrors the rest and reverses the mirrored faces.
// Accepted when the cut was open everywhere, no edge got more than two faces from the join, and no boundary edge
// remains at the plane except at an opening of the input.
JoinResult mirrorAndJoin(const JoinInput& input);

// Mean distance between mirrored input samples and the input surface, divided by the diagonal of what is remeshed
// (debris left out). `distances`, when given, gets the distance of every sample, in world units.
double asymmetry(const std::vector<SurfaceSample>& samples, const Plane& plane, InputSurface* input, std::vector<double>* distances = nullptr);

// True when the source has surface on one side of the plane that has no counterpart on the other, however small the
// mean of asymmetry() is: a connected group of samples of more than 1% of the input area whose mirror images are
// farther than `reach` from the input, or a loose part (not debris) of which most is. `distances` is from asymmetry().
bool oneSided(const std::vector<SurfaceSample>& samples, const std::vector<double>& distances, const Plane& plane, InputSurface* input, double reach);

}
