// SPDX-License-Identifier: MIT
// The .rpmesh file of ENGINE_CONTRACT section 4, and reading and writing whole files.
#pragma once
#include "vecmath.h"

#include <cstdint>
#include <retopro/core_api.h>
#include <string>
#include <vector>

// Polygons, as the core returns them and as the result is written.
struct Mesh {
    std::vector<Vec3> vertices;
    retopro::Faces faces;
};

// Triangles only, as the input is read and cleaned.
struct TriMesh {
    std::vector<Vec3> vertices;
    std::vector<Tri> triangles;
};

// Throws `read_failed` when the file cannot be opened or read.
std::vector<unsigned char> readFile(const std::string& path);

// Writes, flushes and closes `path`. Throws `write_failed` and leaves no file behind.
void writeFile(const std::string& path, const std::vector<unsigned char>& bytes);

// Unaligned little-endian access.
uint32_t loadU32(const unsigned char* bytes);
uint64_t loadU64(const unsigned char* bytes);
float loadF32(const unsigned char* bytes);

// The input mesh. Throws `bad_mesh`, `not_triangles`, `bad_index` or `non_finite`.
TriMesh parseTriangles(const std::vector<unsigned char>& bytes);

// A result mesh for --measure-only: faces of three or more corners. Throws `bad_mesh`, `bad_index` or `non_finite`;
// a face with fewer than three corners is `bad_mesh`.
Mesh parsePolygons(const std::vector<unsigned char>& bytes);

std::vector<unsigned char> serialiseMesh(const Mesh& mesh);
