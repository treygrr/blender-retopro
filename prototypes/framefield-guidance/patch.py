import re
R='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/proto/src/AutoRemesher/'
def ed(fn,reps):
    s=open(R+fn).read()
    for a,b in reps:
        assert s.count(a)==1,(fn,s.count(a),a[:80]); s=s.replace(a,b)
    open(R+fn,'w').write(s)
ed('framefield.h',[('#include <AutoRemesher/Vector3>','#include <AutoRemesher/Guides>\n#include <AutoRemesher/Vector3>'),
 ('        std::vector<Vector3>* field);','        std::vector<Vector3>* field, const FaceGuides* guides = nullptr,\n        const GuideSettings* settings = nullptr, const EdgeSet* hardEdges = nullptr);')])
ed('framefield.cpp',[
 ('    std::vector<Vector3>* field)\n{\n    if (nullptr == field','    std::vector<Vector3>* field, const FaceGuides* guides, const GuideSettings* settings, const EdgeSet* hardEdges)\n{\n    if (nullptr == field'),
 ('if (oppositeCornerIndex != SurfaceMesh::npos && std::fabs(mesh.normalAngle(cornerIndex)) <= sharpRadians)\n                continue;',
  'const bool userHard = nullptr != hardEdges && 0 != hardEdges->count(edgeKey(mesh.cornerVertex(cornerIndex), mesh.cornerVertex(mesh.nextCorner(cornerIndex))));\n            if (!userHard && oppositeCornerIndex != SurfaceMesh::npos && std::fabs(mesh.normalAngle(cornerIndex)) <= sharpRadians)\n                continue;'),
 ('    std::vector<std::array<double, 6>> vertexTensor(mesh.vertexCount());',
  '''    const bool hasGuides = nullptr != guides && guides->direction.size() == faces;
    std::vector<double> guidePeriodic(hasGuides ? 2 * faces : 0, 0.0);
    if (hasGuides)
        for (size_t faceIndex = 0; faceIndex < faces; ++faceIndex)
            if (guides->weight[faceIndex] > 0.0) {
                const double fieldAngle = kSymmetry * tangentAngle(guides->direction[faceIndex], facetBases[faceIndex]);
                guidePeriodic[2 * faceIndex] = std::cos(fieldAngle);
                guidePeriodic[2 * faceIndex + 1] = std::sin(fieldAngle);
                if (guides->hard[faceIndex] && !locked[faceIndex]) {
                    periodic[2 * faceIndex] = guidePeriodic[2 * faceIndex];
                    periodic[2 * faceIndex + 1] = guidePeriodic[2 * faceIndex + 1];
                    locked[faceIndex] = 1;
                }
            }

    std::vector<std::array<double, 6>> vertexTensor(mesh.vertexCount());'''),
 ('            certaintyValue /= maximumCertainty;\n','            certaintyValue /= maximumCertainty;\n    if (hasGuides && nullptr != settings && settings->dampCurvature)\n        for (size_t faceIndex = 0; faceIndex < faces; ++faceIndex)\n            certainty[faceIndex] *= 1.0 - guides->falloff[faceIndex];\n'),
 ('    std::vector<double> solved;\n','''    // Unlike the certainty rows, the guide rows keep their right hand side for all
    // five rounds: the loop below resets the certainty targets to the last solution.
    if (hasGuides)
        for (size_t f = 0; f < faces; ++f)
            if (!locked[f] && guides->weight[f] > 0.0) {
                system.addEnergy({ { 2 * f, 1.0 } }, guidePeriodic[2 * f], guides->weight[f]);
                system.addEnergy({ { 2 * f + 1, 1.0 } }, guidePeriodic[2 * f + 1], guides->weight[f]);
            }

    std::vector<double> solved;\n''')])
ed('singularitysimplifier.h',[('    void simplify();','    void setFrozenFaces(const std::vector<char>* faces) { m_frozenFaces = faces; }\n    void simplify();'),
 ('    std::vector<Vector3>* m_field;','    std::vector<Vector3>* m_field;\n    const std::vector<char>* m_frozenFaces = nullptr;')])
ed('singularitysimplifier.cpp',[('        bool frozen = false;\n','        bool frozen = nullptr != m_frozenFaces && f < m_frozenFaces->size() && (*m_frozenFaces)[f];\n')])
ed('quadparameterizer.h',[('#include <AutoRemesher/Progress>','#include <AutoRemesher/Guides>\n#include <AutoRemesher/Progress>'),
 ('        const ProgressHandler* progressHandler = nullptr);','''        const ProgressHandler* progressHandler = nullptr,
        const FaceGuides* guides = nullptr, const GuideSettings* settings = nullptr,
        const EdgeSet* hardEdges = nullptr, const std::vector<GuideStroke>* strokes = nullptr,
        double absoluteScale = 0.0);''')])
ed('quadparameterizer.cpp',[
 ('        const std::vector<Vector3>& normals, double hardEdgeDegrees)\n    {\n        if (mesh.oppositeCorner(c) != SurfaceMesh::npos && ','        const std::vector<Vector3>& normals, double hardEdgeDegrees, const EdgeSet* hardEdges)\n    {\n        const bool userHard = nullptr != hardEdges && 0 != hardEdges->count(edgeKey(mesh.cornerVertex(c), mesh.cornerVertex(mesh.nextCorner(c))));\n        if (!userHard && mesh.oppositeCorner(c) != SurfaceMesh::npos && '),
 ('const std::vector<Vector3>& normals, double hardEdgeDegrees)\n    {\n        const size_t corners','const std::vector<Vector3>& normals, double hardEdgeDegrees, const EdgeSet* hardEdges)\n    {\n        const size_t corners'),
 ('edgeConstraint(mesh, c, field, normals, hardEdgeDegrees)','edgeConstraint(mesh, c, field, normals, hardEdgeDegrees, hardEdges)'),
 ('        normals, hardEdgeDegrees);\n    if (track','        normals, hardEdgeDegrees, hardEdges);\n    if (track'),
 ('        double scale;\n    };','        double scale;\n        const FaceGuides* guides;\n        const GuideSettings* settings;\n        const std::vector<GuideStroke>* strokes;\n    };'),
 ('        std::vector<Vector3>* field)\n    {\n        const size_t faceCount = mesh.faceCount();\n        const bool hasFaceScaling','        std::vector<Vector3>* field, const FaceGuides* guides, const GuideSettings* settings)\n    {\n        const size_t faceCount = mesh.faceCount();\n        const bool hasFaceScaling'),
 ('                anchored[mesh.cornerFace(c)] = 1;\n','                anchored[mesh.cornerFace(c)] = 1;\n        const bool guided = nullptr != guides && guides->weight.size() == faceCount && nullptr != settings && settings->anchorCurl;\n'),
 ('                system.addEnergy({ { 3 * f, 1.0 } }, 0.0, regularization);','                system.addEnergy({ { 3 * f, 1.0 } }, 0.0, regularization + (guided ? guides->weight[f] : 0.0));'),
 ('                const double weight = su * sv;','                const double weight = su * sv * (nullptr != ctx.guides && nullptr != ctx.settings && f < ctx.guides->falloff.size() ? 1.0 + ctx.settings->coverBoost * ctx.guides->falloff[f] : 1.0);'),
 ('        const size_t variables = 2 * uvVariables;','''        const size_t strokeCount = nullptr != ctx.strokes && nullptr != ctx.settings && 1 == ctx.settings->loopMode ? ctx.strokes->size() : 0;
        const size_t strokeVariables = 2 * uvVariables;
        const size_t variables = strokeVariables + strokeCount;'''),
 ('        s.addConstraint(0, 1);\n        s.addConstraint(1, 1);','''        // Soft iso-line rows: the stroke is asked to sit on the integer line K, one
        // integer unknown per stroke, carried from face to face by the transitions.
        for (size_t k = 0; k < strokeCount; ++k) {
            const GuideStroke& stroke = (*ctx.strokes)[k];
            if (stroke.kind != GuideStroke::Loop)
                continue;
            s.setVariablePeriod(strokeVariables + k, 1);
            const std::vector<StrokeSample> samples = traceStroke(mesh, stroke);
            if (samples.empty())
                continue;
            const auto alongU = [&](size_t f, const Vector3& t) { return std::fabs(Vector3::dotProduct(t, field[f])) > std::fabs(Vector3::dotProduct(t, unit(Vector3::crossProduct(normals[f], field[f]), t))); };
            size_t face = samples[0].face;
            int coord = alongU(face, samples[0].tangent) ? 1 : 0;
            double sign = 1.0;
            std::vector<std::pair<size_t, double>> offset; // value on the stroke = sign * K + sum offset
            size_t breaks = 0, rows = 0;
            for (const StrokeSample& sample : samples) {
                if (sample.face != face) {
                    // shortest face path (usually one step) from the previous sample's face
                    std::vector<size_t> through(mesh.faceCount(), SurfaceMesh::npos); std::queue<size_t> q; q.push(face); size_t visited = 0; through[face] = 0;
                    while (!q.empty() && sample.face != q.front() && ++visited < 400) { const size_t f = q.front(); q.pop();
                        for (size_t c = 3 * f; c < 3 * f + 3; ++c) { const size_t g = mesh.adjacentFace(c); if (g != SurfaceMesh::npos && through[g] == SurfaceMesh::npos) { through[g] = c; q.push(g); } } }
                    if (through[sample.face] == SurfaceMesh::npos) { ++breaks; continue; }
                    std::vector<size_t> steps; for (size_t f = sample.face; f != face; f = mesh.cornerFace(through[f])) steps.push_back(through[f]);
                    for (auto it = steps.rbegin(); it != steps.rend(); ++it) {
                        const size_t c = *it, tc = uvVariables + 2 * c + coord; const int r = (rotation[c] % 4 + 4) % 4;
                        // here(coord) = flip * there(coord') + t  =>  there = flip * (here - t)
                        double flip = 1.0; int next = coord;
                        if (r == 1) { next = 1 - coord; flip = coord == 0 ? 1.0 : -1.0; } else if (r == 2) flip = -1.0; else if (r == 3) { next = 1 - coord; flip = coord == 0 ? -1.0 : 1.0; }
                        if (seam[c]) offset.push_back({ tc, -1.0 });
                        for (auto& o : offset) o.second *= flip;
                        sign *= flip; coord = next;
                    }
                    face = sample.face;
                }
                std::vector<std::pair<size_t, double>> row;
                for (size_t l = 0; l < 3; ++l) if (sample.b[l] > 1e-9) row.push_back({ 2 * (3 * face + l) + coord, sample.b[l] });
                row.push_back({ strokeVariables + k, -sign });
                for (const auto& o : offset) row.push_back({ o.first, -o.second });
                s.addEnergy(row, 0.0, ctx.settings->loopWeight * scale * scale); ++rows;
            }
            std::cerr << "Soft iso-line " << k << ": " << rows << " rows, " << breaks << " breaks" << std::endl;
        }
        s.addConstraint(0, 1);
        s.addConstraint(1, 1);'''),
 ('    const ProgressHandler* progressHandler)\n{\n    const auto report','    const ProgressHandler* progressHandler, const FaceGuides* guides, const GuideSettings* settings,\n    const EdgeSet* hardEdges, const std::vector<GuideStroke>* strokes, double absoluteScale)\n{\n    const auto report'),
 ('    const double scale = std::max(1e-12, scaling * mesh.averageEdgeLength());','    const double scale = absoluteScale > 0.0 ? absoluteScale : std::max(1e-12, scaling * mesh.averageEdgeLength());'),
 ('1e-4, &activeScalingU, &activeScalingV, &result->field);','1e-4, &activeScalingU, &activeScalingV, &result->field, guides, settings);\n    if (nullptr != debugFields)\n        (*debugFields)["3_curl"] = result->field;'),
 ('activeScalingU, activeScalingV, faceScaling, scale };','activeScalingU, activeScalingV, faceScaling, scale, guides, settings, strokes };')])
ed('parameterizer.h',[('#include <AutoRemesher/Progress>','#include <AutoRemesher/Guides>\n#include <AutoRemesher/Progress>'),
 ('    bool parameterize();\n','    void setGuides(const std::vector<GuideStroke>* strokes, const GuideSettings* settings, const EdgeSet* hardEdges)\n    {\n        m_strokes = strokes;\n        m_settings = settings;\n        m_hardEdges = hardEdges;\n    }\n    void setTargetEdgeLength(double length) { m_targetEdgeLength = length; }\n\n    bool parameterize();\n'),
 ('    ProgressHandler m_progressHandler;\n','    ProgressHandler m_progressHandler;\n    const std::vector<GuideStroke>* m_strokes = nullptr;\n    const GuideSettings* m_settings = nullptr;\n    const EdgeSet* m_hardEdges = nullptr;\n    double m_targetEdgeLength = 0.0;\n')])
ed('parameterizer.cpp',[
 ('    report(0.03f, "Solving frame field");','''    FaceGuides guides;
    double absoluteScale = 0.0;
    if (nullptr != m_strokes && nullptr != m_settings && !m_strokes->empty())
        projectGuides(topology, *m_strokes, *m_settings, &guides);
    if (nullptr != m_settings && m_settings->sizing) {
        // Same multiplier as the resampler, renormalized so the painted map moves the
        // quad budget around instead of changing it.
        double area = 0.0, density = 0.0;
        for (size_t f = 0; f < topology.faceCount(); ++f) {
            const auto& t = topology.triangle(f);
            faceScalingField[f] *= m_settings->sizing((topology.position(t[0]) + topology.position(t[1]) + topology.position(t[2])) / 3.0);
            const double a = Vector3::area(topology.position(t[0]), topology.position(t[1]), topology.position(t[2]));
            area += a;
            density += a / (faceScalingField[f] * faceScalingField[f]);
        }
        const double shift = std::sqrt(density / area);
        for (double& value : faceScalingField)
            value *= shift;
        absoluteScale = m_scaling * m_targetEdgeLength;
    }
    const FaceGuides* activeGuides = guides.empty() ? nullptr : &guides;

    report(0.03f, "Solving frame field");'''),
 ('                   &field)) {\n        std::cerr << "Frame','                   &field, activeGuides, m_settings, m_hardEdges)) {\n        std::cerr << "Frame'),
 ('    SingularitySimplifier simplifier(topology, &field);\n','''    if (nullptr != debugFields)
        (*debugFields)["1_frame"] = field;
    SingularitySimplifier simplifier(topology, &field);
    std::vector<char> frozen(topology.faceCount(), 0);
    if (nullptr != m_settings && m_settings->freezeSimplifier) {
        if (nullptr != activeGuides)
            for (size_t f = 0; f < frozen.size(); ++f)
                frozen[f] = guides.hard[f] || guides.falloff[f] > .25;
        simplifier.setFrozenFaces(&frozen);
    }
'''),
 ('    //faceScalingField = computeConformalScaling','    if (nullptr != debugFields)\n        (*debugFields)["2_simplified"] = field;\n    //faceScalingField = computeConformalScaling'),
 ('            coverProgress ? &coverProgress : nullptr)) {','            coverProgress ? &coverProgress : nullptr,\n            activeGuides, m_settings, m_hardEdges, m_strokes, absoluteScale)) {')])
ed('quadextractor.h',[('    bool extract();\n\nprivate','    // Vertices that start on one of these segments only slide along them while smoothing.\n    void setHeldCurves(const std::vector<std::pair<Vector3, Vector3>>* curves) { m_heldCurves = curves; }\n\n    bool extract();\n\nprivate'),
 ('    ProgressHandler m_progressHandler;\n','    ProgressHandler m_progressHandler;\n    const std::vector<std::pair<Vector3, Vector3>>* m_heldCurves = nullptr;\n')])
ed('quadextractor.cpp',[
 ('    // Both passes below already read one buffer','''    std::vector<char> held(m_remeshedVertices.size(), 0);
    const auto toCurve = [&](const Vector3& p) {
        Vector3 best = p;
        double bestDistance = std::numeric_limits<double>::max();
        for (const auto& segment : *m_heldCurves) {
            const Vector3 d = segment.second - segment.first;
            const double t = std::max(0.0, std::min(1.0, Vector3::dotProduct(p - segment.first, d) / std::max(1e-300, d.lengthSquared())));
            const Vector3 q = segment.first + d * t;
            if ((q - p).lengthSquared() < bestDistance) {
                bestDistance = (q - p).lengthSquared();
                best = q;
            }
        }
        return best;
    };
    if (nullptr != m_heldCurves && !m_heldCurves->empty())
        tbb::parallel_for(tbb::blocked_range<size_t>(0, held.size()), [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i)
                held[i] = (toCurve(m_remeshedVertices[i]) - m_remeshedVertices[i]).length() < 1e-3 * averageEdgeLength;
        });

    // Both passes below already read one buffer'''),
 ('''                    for (const auto& neighbor : neighbors[i])
                        center += m_remeshedVertices[neighbor];
                    center /= (double)neighbors[i].size();''','''                    size_t used = 0;
                    for (const auto& neighbor : neighbors[i])
                        if (!held[i] || held[neighbor])
                            center += m_remeshedVertices[neighbor], ++used;
                    if (0 == used || (held[i] && used != 2))
                        continue;
                    center /= (double)used;'''),
 ('                    Vector3 projected;\n                    if (projectToTargetMesh(smoothedVertices[i], &projected))','                    Vector3 projected;\n                    if (held[i])\n                        smoothedVertices[i] = toCurve(smoothedVertices[i]);\n                    else if (projectToTargetMesh(smoothedVertices[i], &projected))')])
ed('autoremesher.h',[('#include <AutoRemesher/Progress>','#include <AutoRemesher/Guides>\n#include <AutoRemesher/Progress>'),
 ('    const std::vector<Vector3>& remeshedVertices()','    void setGuides(const std::vector<GuideStroke>& strokes, const GuideSettings& settings)\n    {\n        m_guides = strokes;\n        m_guideSettings = settings;\n    }\n\n    const std::vector<Vector3>& remeshedVertices()'),
 ('        size_t islandIndex,\n        DecimationStats* decimationStats,','        const GuideSettings* guideSettings,\n        size_t islandIndex,\n        DecimationStats* decimationStats,'),
 ('    void* m_tag = nullptr;\n','    void* m_tag = nullptr;\n    std::vector<GuideStroke> m_guides;\n    GuideSettings m_guideSettings;\n')])
ed('autoremesher.cpp',[
 ('    double smoothNormalDegrees,\n    size_t islandIndex,\n    DecimationStats* decimationStats,','    double smoothNormalDegrees,\n    const GuideSettings* guideSettings,\n    size_t islandIndex,\n    DecimationStats* decimationStats,'),
 ('    if (nullptr != adaptiveFieldTimeUs) {','''    if (nullptr != guideSettings && guideSettings->sizing && !vertices.empty()) {
        if (vertexTargetLengths.empty())
            vertexTargetLengths.assign(vertices.size(), voxelSize);
        for (size_t v = 0; v < vertices.size(); ++v)
            vertexTargetLengths[v] *= guideSettings->sizing(vertices[v]);
        double area = 0.0, density = 0.0;
        for (const auto& t : triangles) {
            const double a = Vector3::area(vertices[t[0]], vertices[t[1]], vertices[t[2]]), l = (vertexTargetLengths[t[0]] + vertexTargetLengths[t[1]] + vertexTargetLengths[t[2]]) / 3.0;
            area += a;
            density += a * voxelSize * voxelSize / (l * l);
        }
        const double shift = std::sqrt(density / std::max(area, 1e-300));
        for (double& l : vertexTargetLengths)
            l *= shift;
    }
    if (nullptr != adaptiveFieldTimeUs) {'''),
 ('        double smoothNormalDegrees;\n    };','        double smoothNormalDegrees;\n        const std::vector<GuideStroke>* guides = nullptr;\n        const GuideSettings* guideSettings = nullptr;\n        EdgeSet hardEdges;\n        std::vector<std::pair<Vector3, Vector3>> heldCurves;\n    };'),
 ('                context.smoothNormalDegrees = m_smoothNormalDegrees;\n','                context.smoothNormalDegrees = m_smoothNormalDegrees;\n                context.guides = &m_guides;\n                context.guideSettings = &m_guideSettings;\n'),
 ('ctx.sharpEdgeDegrees, ctx.smoothNormalDegrees, i, m_decimationStats,','ctx.sharpEdgeDegrees, ctx.smoothNormalDegrees, ctx.guideSettings, i, m_decimationStats,'),
 ('                    (*m_islandVertices)[i] = ctx.vertices;','''                    if (2 == ctx.guideSettings->loopMode) {
                        ctx.hardEdges = embedLoops(&ctx.vertices, ctx.triangles, *ctx.guides);
                        if (ctx.guideSettings->curveSmoothing)
                            for (const auto& edge : ctx.hardEdges)
                                ctx.heldCurves.push_back({ ctx.vertices[edge.first], ctx.vertices[edge.second] });
                    }
                    (*m_islandVertices)[i] = ctx.vertices;'''),
 ('                bool parameterizeSucceeded = true;\n','                thread.parameterizer->setGuides(thread.island->guides, thread.island->guideSettings, &thread.island->hardEdges);\n                thread.parameterizer->setTargetEdgeLength(thread.island->voxelSize);\n                bool parameterizeSucceeded = true;\n'),
 ('                    if (!thread.remesher->extract()) {','                    thread.remesher->setHeldCurves(&thread.island->heldCurves);\n                    if (!thread.remesher->extract()) {')])
print('patched')
# --- density: conformal connection (the field turns where the painted size changes) ---
ed('guides.h',[('    std::function<double(const Vector3&)> sizing;','    bool conformalField = true;   // feed the painted size into the frame field connection\n    std::function<double(const Vector3&)> sizing;')])
ed('framefield.h',[('const EdgeSet* hardEdges = nullptr);','const EdgeSet* hardEdges = nullptr,\n        const std::vector<double>* vertexLogSize = nullptr);')])
ed('framefield.cpp',[('const EdgeSet* hardEdges)\n{','const EdgeSet* hardEdges, const std::vector<double>* vertexLogSize)\n{'),
 ('        const double transport = -kSymmetry','        double transport = -kSymmetry'),
 ('        const double co = std::cos(transport)','''        if (nullptr != vertexLogSize && vertexLogSize->size() == mesh.vertexCount()) {
            const auto cotangent = [&](size_t corner) {
                const Vector3 a = mesh.edgeVector(mesh.nextCorner(corner)), b = mesh.edgeVector(mesh.previousCorner(corner));
                const double cross = Vector3::crossProduct(-a, b).length();
                return cross > 1e-20 ? Vector3::dotProduct(-a, b) / cross : 0.0;
            };
            const double dual = std::max(-1.0, std::min(3.0, .5 * (cotangent(c) + cotangent(other))));
            transport += kSymmetry * dual * ((*vertexLogSize)[mesh.cornerVertex(mesh.nextCorner(c))] - (*vertexLogSize)[mesh.cornerVertex(c)]);
        }
        const double co = std::cos(transport)''')])
ed('parameterizer.cpp',[('    double absoluteScale = 0.0;\n','    double absoluteScale = 0.0;\n    std::vector<double> vertexLogSize;\n'),
 ('        absoluteScale = m_scaling * m_targetEdgeLength;\n','''        absoluteScale = m_scaling * m_targetEdgeLength;
        if (m_settings->conformalField) {
            vertexLogSize.resize(topology.vertexCount());
            for (size_t v = 0; v < vertexLogSize.size(); ++v)
                vertexLogSize[v] = std::log(m_settings->sizing(topology.position(v)));
        }
'''),
 ('activeGuides, m_settings, m_hardEdges)) {\n        std::cerr << "Frame','activeGuides, m_settings, m_hardEdges,\n                   vertexLogSize.empty() ? nullptr : &vertexLogSize)) {\n        std::cerr << "Frame'),
 ('                frozen[f] = guides.hard[f] || guides.falloff[f] > .25;\n','''                frozen[f] = guides.hard[f] || guides.falloff[f] > .25;
        if (!vertexLogSize.empty())
            for (size_t f = 0; f < frozen.size(); ++f) {
                const auto& t = topology.triangle(f);
                const double a = vertexLogSize[t[0]], b = vertexLogSize[t[1]], d = vertexLogSize[t[2]];
                if (std::max(a, std::max(b, d)) - std::min(a, std::min(b, d)) > .02)
                    frozen[f] = 1;
            }
''')])
