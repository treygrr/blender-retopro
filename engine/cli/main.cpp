// SPDX-License-Identifier: MIT
// retopro-engine: the command line of docs/ENGINE_CONTRACT.md around the AutoRemesher core.
//
//   options.*        command line                      pipeline.*       the run: clean, cut, fit, mirror, measure, write
//   platform.*       everything that differs by system clean.*          welding, winding, non-manifold edges, debris
//   rpmesh.*         mesh file                         symmetry.*       cut at the plane, mirror and join
//   rpguides.*       guides file                       fit.*            count fitting
//   events.*         stdout protocol                   measure.*        topology, coverage, strokes
//   json_writer.h    JSON text                         strokes.*        the stroke filter
//   surface_index.*  closest point on triangles        vecmath.h        vectors without absolute epsilons
#include "events.h"
#include "options.h"
#include "pipeline.h"
#include "platform.h"

#include <chrono>
#include <exception>
#include <new>

int main(int argc, char** argv)
{
    platform::setUp();
    const auto started = std::chrono::steady_clock::now();
    const std::vector<std::string> arguments = platform::arguments(argc, argv);
    if (1 == arguments.size() && "--version" == arguments[0]) {
        events::version();
        return ExitOk;
    }
    events::start();
    const auto fail = [](const EngineError& error) {
        events::error(error);
        return (int)error.exit;
    };
    try {
        return runPipeline(parseOptions(arguments), started);
    } catch (const EngineError& error) {
        return fail(error);
    } catch (const std::bad_alloc&) {
        return fail(EngineError(ExitInternal, "internal", "Out of memory"));
    } catch (const std::exception& error) {
        return fail(EngineError(ExitInternal, "internal", error.what()));
    } catch (...) {
        return fail(EngineError(ExitInternal, "internal", "Unknown error"));
    }
}
