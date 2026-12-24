# Licence audit: modified AutoRemesher core in a Blender extension

Audited tree: AutoRemesher master `1068b15` (v1.2.0). Engineering audit, not legal advice.

Labels: **[RUN]** checked by executing a tool; **[READ]** read in the source; **[SEARCH]** search-engine summary only
(extensions.blender.org and www.blender.org returned HTTP 403 to WebFetch, and the manual pages gave no text to curl, so those pages were NOT read directly); **[INFER]** judgement.

## 1. Conclusion

1. No GPL- or LGPL-licensed code is compiled into or included by the core. [RUN]
2. Every component is GPL-3.0 compatible. License the addon **GPL-3.0-or-later**. GPL-2.0-only is not usable: Apache-2.0 (oneTBB, Eigen's BFloat16.h) is incompatible with GPLv2. [INFER, standard licence analysis]
3. The core fork can stay MIT in its own source files; the combined extension is distributed under GPL-3.0-or-later.
4. Biggest open issue is hosting, not licence: extensions.blender.org's terms reportedly require source "fully written in Python" and disallow external pre-compiled packages (section 6).

## 2. What the `comiso|libqex|CGAL|geogram|openvdb` match is

`autoremesher.pro:110` is a comment in the `win32-g++` block: "...but Geogram and Eigen produce very large translation units...". It compiles nothing. [READ]
A case-insensitive grep matched five files: that one plus README.md:3, CHANGELOGS.md, ACKNOWLEDGEMENTS.html, and thirdparty/eigen/CHANGELOG.md:1276 (a CGAL::Gmpq bug note). None is code. [RUN]

Dependency check [RUN]: `clang++ -std=c++14 -M` on all 17 core translation units (12 in src/AutoRemesher, 3 isotropicremesher, 2 meshoptimizer), with the vendored TBB headers and Accelerate enabled, arm64. All 17 preprocessed. 380 path entries inside the repo (some duplicate spellings), all from: src/AutoRemesher + include/, Eigen/ (297), isotropicremesher, meshoptimizer (3), tbb/include (26).
Limit: this was arm64/macOS. x86 builds pull other Eigen arch headers (SSE/AVX). A grep of all of `Eigen/` for GPL/LGPL terms finds only IncompleteLUT.h (below).

GPL mentions that do exist in the tree, all harmless to us:

| Where | Status |
|---|---|
| ACKNOWLEDGEMENTS.html: CoMISo, libQEx, CGAL (also OpenVDB, OpenMesh, c-blosc, OpenEXR, libigl, zlib, clapack) | Stale for the core. None is vendored or included |
| Eigen/src/IterativeLinearSolvers/IncompleteLUT.h:93 | IS included. Derived from LGPL SPARSKIT, but the header states Saad gave permission to relicense to MPL2 |
| thirdparty/eigen/bench/btl/** | GPL benchmarks; not compiled. Do not copy into our repo |
| thirdparty/eigen/unsupported/Eigen/FFT | Mentions GPL (FFTW); not included |
| thirdparty/eigen COPYING.MPL2 / LICENSE | MPL text naming GPL as a "Secondary License" |
| thirdparty/tbb/examples/graph/fgbzip2, tbb/doc jquery | Not compiled |

`-lz` in autoremesher.pro is unused by the core includes: no zlib header is included. [RUN]

## 3. Provenance of the core

- Headers: all 29 files in src/AutoRemesher and all 10 source files in isotropicremesher carry Jeremy HU's copyright; the src/AutoRemesher files have the full MIT permission text. No header cites another project. [RUN]
- History: 1.0.0-alpha.3 and beta.3 were GPLv3 [RUN: tag LICENSE files]. Commit 533c6bada (2026-07-05) relicensed to MIT. Commit 8c9f01f57 (2026-08-09) replaced Geogram with the native parameterizer.
- Right to relicense: GitHub history before the relicence shows only "Jeremy HU" / "huxingyi" as commit authors (first outside commit 2026-07-08). [RUN] So he could relicense his own code. This cannot exclude third-party code pasted in without attribution.
- Later contributors (Kwizatz, Plixo2, mvanhorn, 09bravo, animaone) contributed to an MIT repo; no CLA was seen. Normal inbound=outbound practice. [INFER]

### Copy detection [RUN]
Script `/private/tmp/claude-501/s/798345119775/scratchpad/work/license-audit/sim.py`: share of each current core .cpp's token n-grams found in the former dependencies (from the old tags). Exact 20-token runs, and identifier-normalised 45-token runs (survives renaming).

| Corpus | exact n=20 | normalised n=45 |
|---|---|---|
| CoMISo (GPL) | 0.0% in all files | 0.0% |
| libQEx (GPL) | 0.0% | 0.0% |
| CGAL PMP/AABB/BGL subset | max 0.3% (autoremesher, parameterizer) | max 0.4% (autoremesher) |
| libigl (MPL2, incl. copyleft/) | max 0.1% (quadextractor) | 0.0% |
| OpenMesh | 0.0% | max 0.1% |
| Geogram quad_cover + mesh_frame_field (BSD-3) | 0.7% of quadparameterizer | 0.4% |
| all exploragram | same 0.7% | max 0.6% (mixedintegerleastsquares) |

I inspected only the Geogram quad_cover hits: `quadparameterizer.cpp:260-265` has the same 4x2x2 quarter-turn table as `quad_cover.cpp:92` (`Rot[4][2][2]`), which is plain rotation matrices; the other is a loop header. The small CGAL/libigl/OpenMesh hits were not inspected line by line.
Not detectable this way: rewriting while looking at the original (translation-style derivation). The new parameterizer implements the same QuadCover approach as Geogram, and upstream still ships Inria's BSD-3 `quad_cover` notice. Including that notice costs nothing, so do it.

## 4. Components needed by the core

| Component | Version | SPDX | Used as | Obligations |
|---|---|---|---|---|
| AutoRemesher core | 1.2.0 | MIT | compiled, modified | Keep copyright + permission text |
| isotropicremesher | vendored | MIT | compiled | Same (notice says 2020-2021 Jeremy HU) |
| meshoptimizer (simplifier.cpp, indexgenerator.cpp, .h) | 1.2 | MIT | compiled | Same |
| Eigen | 5.0.1 | MPL-2.0 | headers, compiled in | s3.2: tell recipients how to get Eigen source; publish any changes to Eigen files under MPL-2.0; keep file notices. No used header has the "Incompatible With Secondary Licenses" notice, so GPL combination is allowed (s3.3) |
| - Eigen MKL_support.h (Intel) | | BSD-3-Clause | header | Reproduce notice |
| - Eigen BFloat16.h (TensorFlow Authors) | | Apache-2.0 | header | Licence text, keep notices |
| - Eigen Half.h (Fabian Giesen) | | permissive BSD-style | header | Notice (safe to include) |
| - Eigen Eigen_Colamd.h (Univ. of Florida) | | custom permissive | header | Notice and availability must be accessible to END USERS |
| - Eigen SparseLU*/SparseColEtree (Xerox/SuperLU) | | custom permissive | header | Retain notice, state modified |
| - Eigen InverseSize4.h (Intel 2001) | | custom permissive | header | Notice in all copies |
| - Eigen Geometry/AlignedBox.h, `transform()` (Willow Garage, Open Source Robotics Foundation) | | BSD-3-Clause | header | Reproduce notice. Added after the study, see the note below the table |
| - isotropicremesher vector2.h, `isInPolygon` (PNPOLY, W. Randolph Franklin) | | custom permissive (MIT-like, no endorsement) | compiled | Reproduce the copyright notice in binary packages. Added after the study |
| TBB | vendored 2017 (iface 9100) or system oneTBB 2021+ | Apache-2.0 | linked | Licence text; state changes if modified; NOTICE if the version we ship has one (vendored tree has none) |
| Apple Accelerate | macOS | system framework | linked dynamically | None to bundle; GPLv3 "System Libraries" exception [INFER]. Can be compiled out with AUTO_REMESHER_USE_ACCELERATE=0/undefined [not built] |
| Geogram quad_cover | not present | BSD-3-Clause | algorithm ancestor | Courtesy/precautionary notice |

Eigen's COPYING.MINPACK does not apply: no included header mentions Minpack. [RUN]

Added on 2026-12-23, after the study: the two rows for `AlignedBox.h` and PNPOLY. The study's header scan missed both. The
packaging agents found them when they repeated the scan for arm64 and x86_64 on the vendored tree (`engine/third_party`);
both notices are in `addon/retopro/THIRD_PARTY_NOTICES.txt` and in section 8 below.
Not needed by the core: Qt (LGPL/GPL), QtAwesome, QtWaitingSpinner, Dark Fusion palette gist, common-3d-test-models. Do not copy the GUI, icons or test models.

TBB note: Blender 5.3 ships its own `Contents/Resources/lib/libtbb.dylib` (oneTBB v2022.3.0 per Blender's license.md). Linking to it means we redistribute no TBB binary, but header-only TBB code is still compiled in, so keep the Apache notice anyway. Whether linking to it works is another researcher's question.

## 5. Manifest

Tested [RUN], Blender 5.3.1: a full manifest with this one-entry licence list passed `extension validate`.

```toml
license = [
  "SPDX:GPL-3.0-or-later",
]
copyright = [
  "2026 <your name>",
  "2020-2026 Jeremy HU",
  "2016-2026 Arseny Kapoulkine",
]
```
(A five-entry list, GPL-3.0-or-later, MIT, MPL-2.0, Apache-2.0, BSD-3-Clause, passed both `extension validate` and `extension build`.)

- `license` must be a non-empty list of non-empty strings; the local validator does NOT check SPDX ids or GPL compatibility (`blender_ext.py:1749, 2095`). A pass proves format only. [READ]
- `copyright` entries must be "YEAR Name" or "YEAR-YEAR Name" (`blender_ext.py:1902`). [READ]
- The platform reportedly requires GPL v3.0 or later for add-ons; its validator was changed to enforce it. [SEARCH: docs.blender.org manual "Extension Licenses"; projects.blender.org extensions-website PR 237]
- Recommendation: list only `SPDX:GPL-3.0-or-later` (licence of the whole) and put third-party licences in the notices file. If you want to itemise: `SPDX:MIT`, `SPDX:MPL-2.0`, `SPDX:Apache-2.0`, `SPDX:BSD-3-Clause`. Whether the platform accepts a mixed list was not verified.
- Blender's FAQ reportedly says shared scripts using the Python API must be GPL. [SEARCH] Selling is allowed if buyers get GPL source.
- Bundled assets (icons, images) in platform add-ons reportedly must be CC0. [SEARCH]

## 6. Red flags

1. **Hosting on extensions.blender.org.** The Terms reportedly say: "Source code of the extension must be fully written in Python. Depending on external, pre-compiled packages is not allowed." The Python Wheels manual page reportedly allows binary wheels, but unmodified from PyPI. These conflict and I could not read either page. [SEARCH] Self-hosting (GitHub release zip or own repository) avoids the question. Ask moderators before planning a platform release.
2. **GPL source duty.** Any binary we hand out needs the complete corresponding source: our C++ fork, bindings, build scripts, and Eigen. Publish the exact tagged source beside each release.
3. **Never pull from old AutoRemesher tags** (1.0.0-beta.3 and earlier are GPLv3 with GPL dependencies). GPL-3.0 code would still fit our licence, but would remove the option of an MIT core.
4. **Stale upstream notices.** Do not ship ACKNOWLEDGEMENTS.html; it claims GPL parts we do not have. README.md:3 still says "built on top of Geogram, libigl".
5. **If a closed-source addon is ever wanted**, this plan does not allow it. The FAQ's reported exception covers only programs that run outside Blender without its API. Get legal advice first.
6. **Name.** MIT grants no trademark rights; keep "RetoPro" and credit AutoRemesher. I did not search whether "RetoPro" is already in use.

## 7. Files to bundle

- `LICENSE`: full GPL-3.0 text.
- `licenses/MPL-2.0.txt` (copy thirdparty/eigen/COPYING.MPL2), `licenses/Apache-2.0.txt` (copy thirdparty/tbb/LICENSE).
- `THIRD_PARTY_NOTICES.txt`: contents of section 8. Link to it from the addon preferences so end users can reach it (COLAMD condition).
- If the core ships as a wheel, put the same files in its `.dist-info/licenses/`.
- Keep all source headers; add our own copyright line to modified files.

## 8. Notices (copied from the tree)

Also state in the file: "This product includes Eigen 5.0.1 (MPL-2.0). Source: https://gitlab.com/libeigen/eigen and in our source release." and "Includes TBB, Copyright (c) 2005-2016 Intel Corporation, Apache-2.0" (adjust years to the TBB version shipped).

### AutoRemesher (MIT)
```
MIT License

Copyright (c) 2026 Dust3D Project <jeremy-at-dust3d dot org>.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### isotropicremesher (MIT)
```
MIT License

Copyright (c) 2020-2021 Jeremy HU <jeremy-at-dust3d dot org>. All rights reserved. 

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### meshoptimizer (MIT)
```
MIT License

Copyright (c) 2016-2026 Arseny Kapoulkine

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Eigen: MKL_support.h (BSD-3-Clause)
```
/*
 Copyright (c) 2011, Intel Corporation. All rights reserved.

 Redistribution and use in source and binary forms, with or without modification,
 are permitted provided that the following conditions are met:

 * Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.
 * Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.
 * Neither the name of Intel Corporation nor the names of its contributors may
   be used to endorse or promote products derived from this software without
   specific prior written permission.

 THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
 ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
 WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR
 ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
 (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
 LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON
 ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
 SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 ********************************************************************************
*/

#ifndef EIGEN_MKL_SUPPORT_H
#define EIGEN_MKL_SUPPORT_H
```

### Eigen: BFloat16.h (Apache-2.0)
```
/* Copyright 2017 The TensorFlow Authors. All Rights Reserved.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
==============================================================================*/
```

### Eigen: Half.h
```
// The conversion routines are Copyright (c) Fabian Giesen, 2016.
// The original license follows:
//
// Copyright (c) Fabian Giesen, 2016
// All rights reserved.
// Redistribution and use in source and binary forms, with or without
// modification, are permitted.
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
// "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
// LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
// A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
// HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
// LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
// DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
// THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
// (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
// OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

```

### Eigen: COLAMD
```
// This file is modified from the colamd/symamd library. The copyright is below

//   The authors of the code itself are Stefan I. Larimore and Timothy A.
//   Davis (davis@cise.ufl.edu), University of Florida.  The algorithm was
//   developed in collaboration with John Gilbert, Xerox PARC, and Esmond
//   Ng, Oak Ridge National Laboratory.
//
//     Date:
//
//   September 8, 2003.  Version 2.3.
//
//     Acknowledgements:
//
//   This work was supported by the National Science Foundation, under
//   grants DMS-9504974 and DMS-9803599.
//
//     Notice:
//
//   Copyright (c) 1998-2003 by the University of Florida.
//   All Rights Reserved.
//
//   THIS MATERIAL IS PROVIDED AS IS, WITH ABSOLUTELY NO WARRANTY
//   EXPRESSED OR IMPLIED.  ANY USE IS AT YOUR OWN RISK.
//
//   Permission is hereby granted to use, copy, modify, and/or distribute
//   this program, provided that the Copyright, this License, and the
//   Availability of the original version is retained on all copies and made
//   accessible to the end-user of any code or package that includes COLAMD
//   or any modified version of COLAMD.
//
//     Availability:
//
//   The colamd/symamd library is available at
//
//       http://www.suitesparse.com
```

### Eigen: SuperLU / Xerox
```
/*

 * NOTE: This file is the modified version of [s,d,c,z]memory.c files in SuperLU

 * -- SuperLU routine (version 3.1) --
 * Univ. of California Berkeley, Xerox Palo Alto Research Center,
 * and Lawrence Berkeley National Lab.
 * August 1, 2008
 *
 * Copyright (c) 1994 by Xerox Corporation.  All rights reserved.
 *
 * THIS MATERIAL IS PROVIDED AS IS, WITH ABSOLUTELY NO WARRANTY
 * EXPRESSED OR IMPLIED.  ANY USE IS AT YOUR OWN RISK.
 *
 * Permission is hereby granted to use or copy this program for any
 * purpose, provided the above notices are retained on all copies.
 * Permission to modify the code and to distribute modified code is
 * granted, provided the above notices are retained, and a notice that
 * the code was modified is included with the above copyright notice.
 */

```

### Eigen: Intel 4x4 inverse
```
//
// Here is the respective copyright and license statement:
//
//   Copyright (c) 2001 Intel Corporation.
//
// Permission is granted to use, copy, distribute and prepare derivative works
// of this library for any purpose and without fee, provided, that the above
// copyright notice and this statement appear in all copies.
// Intel makes no representations about the suitability of this software for
// any purpose, and specifically disclaims all warranties.
// See LEGAL.TXT for all the legal information.
```

### Eigen: AlignedBox.h (BSD-3-Clause)
```
// Function void Eigen::AlignedBox::transform(const Transform& transform)
// is provided under the following license agreement:
//
// Software License Agreement (BSD License)
//
// Copyright (c) 2011-2014, Willow Garage, Inc.
// Copyright (c) 2014-2015, Open Source Robotics Foundation
// All rights reserved.
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions
// are met:
//
//  * Redistributions of source code must retain the above copyright
//    notice, this list of conditions and the following disclaimer.
//  * Redistributions in binary form must reproduce the above
//    copyright notice, this list of conditions and the following
//    disclaimer in the documentation and/or other materials provided
//    with the distribution.
//  * Neither the name of Open Source Robotics Foundation nor the names of its
//    contributors may be used to endorse or promote products derived
//    from this software without specific prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
// "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
// LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS
// FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
// COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT,
// INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
// BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
// LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
// CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
// LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN
// ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
// POSSIBILITY OF SUCH DAMAGE.
```

### isotropicremesher: PNPOLY in vector2.h
```
 *  Vector2::isInPolygon contains code translated from https://wrf.ecse.rpi.edu/Research/Short_Notes/pnpoly.html

 *  Copyright (c) 1970-2003, Wm. Randolph Franklin

 *  Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

 *  Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimers.
 *  Redistributions in binary form must reproduce the above copyright notice in the documentation and/or other materials provided with the distribution.
 *  The name of W. Randolph Franklin may not be used to endorse or promote products derived from this Software without specific prior written permission.
 *  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

### Geogram quad_cover (BSD-3-Clause, precautionary)
```
    /*
    *  Copyright (c) 2000-2022 Inria
    *  All rights reserved.
    *
    *  Redistribution and use in source and binary forms, with or without
    *  modification, are permitted provided that the following conditions are met:
    *
    *  * Redistributions of source code must retain the above copyright notice,
    *  this list of conditions and the following disclaimer.
    *  * Redistributions in binary form must reproduce the above copyright notice,
    *  this list of conditions and the following disclaimer in the documentation
    *  and/or other materials provided with the distribution.
    *  * Neither the name of the ALICE Project-Team nor the names of its
    *  contributors may be used to endorse or promote products derived from this
    *  software without specific prior written permission.
    * 
    *  THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
    *  AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
    *  IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
    *  ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
    *  LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
    *  CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
    *  SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
    *  INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
    *  CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
    *  ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
    *  POSSIBILITY OF SUCH DAMAGE.
    *
    *  Contact: Bruno Levy
    *
    *     https://www.inria.fr/fr/bruno-levy
    *
    *     Inria,
    *     Domaine de Voluceau,
    *     78150 Le Chesnay - Rocquencourt
    *     FRANCE
    *
    */
```

