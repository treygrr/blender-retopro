// SPDX-License-Identifier: MIT
// Steps 3 and 4 of the wrapper pipeline (ARCHITECTURE section 10.5): from whatever the addon sends to what the core
// needs, which is consistently wound triangles without an edge of more than two faces.
#pragma once
#include "rpmesh.h"

#include <cstddef>
#include <cstdint>
#include <vector>

constexpr size_t kMaxIslands = 5000;

// A connected part of the cleaned mesh.
struct Island {
    size_t triangles = 0;
    size_t boundaryEdges = 0;
    double area = 0.0;
    Vec3 centre; // area-weighted
    double diagonal = 0.0; // of its own bounding box
    bool skipped = false; // debris: too small for four quads, not given to the core
};

struct CleanedMesh {
    // Every triangle that survived, debris included, in the order of the input file.
    std::vector<Vec3> vertices;
    std::vector<Tri> triangles;
    std::vector<uint32_t> island; // per triangle
    std::vector<Island> islands; // in the order of their first triangle

    size_t inputVertices = 0, inputTriangles = 0;
    size_t weldedVertices = 0, removedDegenerate = 0, removedDuplicate = 0, reoriented = 0;
    size_t nonmanifoldEdges = 0; // edges of the welded input with more than two faces
    size_t boundaryEdges = 0, boundaryLoops = 0; // of the cleaned mesh
    size_t skippedIslands = 0;
    double area = 0.0; // of all islands, world units
    double diagonal = 0.0; // of the bounding box of the vertices that the input faces use
    // Of the bounding box of the islands that are not debris: the size of the model. A stray triangle far away
    // changes `diagonal`, but must not change a tolerance that is "a share of the model's size".
    double keptDiagonal = 0.0;
};

// Welds at 1e-6 of the diagonal (but never farther than 1% of the median edge of the file), drops degenerate and duplicate triangles, separates what meets in an edge of more
// than two faces, makes the winding consistent and outward, and marks islands smaller than four quads as debris.
// Throws `zero_area`, `too_many_islands` or `no_faces`.
CleanedMesh cleanMesh(const TriMesh& input, size_t targetQuads);

// The islands that are not debris, with their own vertex numbering.
TriMesh keptMesh(const CleanedMesh& cleaned);

// Drops the vertices that no triangle uses and keeps the order of the others.
void compactVertices(TriMesh* mesh);
