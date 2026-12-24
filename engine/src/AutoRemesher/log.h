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
#ifndef AUTO_REMESHER_LOG_H
#define AUTO_REMESHER_LOG_H
#include <cstdlib>
#include <iostream>

namespace AutoRemesher {

// The core's verbose text goes to stderr only when RETOPRO_ENGINE_LOG=1 (ENGINE_CONTRACT section 12).
// Upstream wrote a line per vertex of every boundary loop, which filled megabytes on larger meshes.
inline bool verboseLog()
{
    static const bool enabled = [] {
        const char* value = std::getenv("RETOPRO_ENGINE_LOG");
        return nullptr != value && '1' == value[0] && '\0' == value[1];
    }();
    return enabled;
}

}

// Use like std::cerr:  AUTO_REMESHER_LOG << "text" << std::endl;
// A loop that runs once or not at all: unlike an if, it cannot capture the else of the statement around it.
#define AUTO_REMESHER_LOG                                                                                      \
    for (bool autoRemesherLog = ::AutoRemesher::verboseLog(); autoRemesherLog; autoRemesherLog = false) \
        std::cerr

#endif
