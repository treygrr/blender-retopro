#pragma once
#include <algorithm>
namespace tbb { template<class I> void parallel_sort(I a,I b){ std::sort(a,b);} template<class I,class C> void parallel_sort(I a,I b,C c){ std::sort(a,b,c);} }
