#pragma once
#include <cstddef>
namespace tbb { template<class T> struct blocked_range { T b,e; blocked_range(T b_,T e_,size_t=1):b(b_),e(e_){} T begin() const {return b;} T end() const {return e;} }; }
