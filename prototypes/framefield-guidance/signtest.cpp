#include <AutoRemesher/SurfaceMesh>
#include <cstdio>
#include <cmath>
using namespace AutoRemesher;
int main(){ // convex tent and concave valley, both CCW seen from +z
  for(double z:{-1.0,1.0}){ std::vector<Vector3> V={{0,-1,0},{0,1,0},{1,0,z},{-1,0,z}}; std::vector<std::vector<size_t>> F={{0,2,1},{0,1,3}};
    SurfaceMesh m(V,F); for(size_t c=0;c<3;++c) if(m.oppositeCorner(c)!=SurfaceMesh::npos) printf("%s ridge: n0=(%.2f %.2f %.2f) normalAngle=%.1f deg -> simplifier sharp(>=60)? %d  framefield sharp(|.|>60)? %d\n",z<0?"convex":"concave",m.faceNormal(0).x(),m.faceNormal(0).y(),m.faceNormal(0).z(),m.normalAngle(c)*180/M_PI,m.normalAngle(c)>=M_PI/3,std::fabs(m.normalAngle(c))>M_PI/3); } }
