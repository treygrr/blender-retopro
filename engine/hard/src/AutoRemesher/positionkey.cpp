/*
 *  Copyright (c) 2020 Jeremy HU <jeremy-at-dust3d dot org>. All rights reserved. 
 *
 *  Permission is hereby granted, free of charge, to any person obtaining a copy
 *  of this software and associated documentation files (the "Software"), to deal
 *  in the Software without restriction, including without limitation the rights
 *  to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *  copies of the Software, and to permit persons to whom the Software is
 *  furnished to do so, subject to the following conditions:

 *  The above copyright notice and this permission notice shall be included in all
 *  copies or substantial portions of the Software.

 *  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 *  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 *  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 *  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 *  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 *  OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 *  SOFTWARE.
 */
#include <AutoRemesher/PositionKey>
#include <cmath>

namespace AutoRemesher {

std::int64_t PositionKey::m_toIntFactor = 100000;

PositionKey::PositionKey(const Vector3& v)
    : PositionKey(v.x(), v.y(), v.z())
{
}

PositionKey::PositionKey(double x, double y, double z)
{
    m_position.setX(x);
    m_position.setY(y);
    m_position.setZ(z);

    // RetoPro: rounded, not cut off (the same change as in the organic core). The wrapper scales the longest side
    // of the model to exactly -1..1, so flat sides lie exactly on a grid value, where a crossing point computed from
    // two neighbouring triangles is 1.0 once and 0.9999999999999999 the other time. Cutting off gave these two
    // different keys, and the quad graph broke there (a box 2 x 2 x 1.5 at 8000 quads: 397 irregular vertices).
    //
    // Review round two, finding HC2-3: rounding alone only moved the borders of the cells to the values half-way
    // between two grid values, and plain proportions lie there as well: a flat side at an odd 64th of the half
    // length (47/64 * 100000 = 73437.5) got two keys again (box 2 x 2 x 47/32 at 8000 quads: 378 irregular
    // vertices and 60 triangles, against 8 and 0 at 47.05/64). The borders are moved by a constant that no plain
    // proportion of the model's size hits. They are still there: a side that lies on one by accident breaks as before.
    const double offset = 0.3183098861;
    m_intX = (std::int64_t)std::llround(x * (double)m_toIntFactor + offset);
    m_intY = (std::int64_t)std::llround(y * (double)m_toIntFactor + offset);
    m_intZ = (std::int64_t)std::llround(z * (double)m_toIntFactor + offset);
}

const Vector3& PositionKey::position() const
{
    return m_position;
}

bool PositionKey::operator<(const PositionKey& right) const
{
    if (m_intX < right.m_intX)
        return true;
    if (m_intX > right.m_intX)
        return false;
    if (m_intY < right.m_intY)
        return true;
    if (m_intY > right.m_intY)
        return false;
    if (m_intZ < right.m_intZ)
        return true;
    if (m_intZ > right.m_intZ)
        return false;
    return false;
}

bool PositionKey::operator==(const PositionKey& right) const
{
    return m_intX == right.m_intX && m_intY == right.m_intY && m_intZ == right.m_intZ;
}

}
