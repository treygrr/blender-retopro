import sys,os,math
D=sys.argv[1]
w=lambda n,s:open(os.path.join(D,n),'w').write(s)
w('empty.obj',''); w('onetri.obj','v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'); w('nan.obj','v nan 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
w('degenerate.obj','v 0 0 0\nv 0 0 0\nv 0 0 0\nf 1 2 3\n'*1)
w('badindex.obj','v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n')
L=[l for l in open(os.path.join(D,'sculpt_80k.obj')) if l[0] in 'vf']
V=[l for l in L if l[0]=='v']; F=[l for l in L if l[0]=='f']
def sc(k,o=0): return ['v '+' '.join(repr(float(x)*k+o) for x in l.split()[1:4])+'\n' for l in V]
w('tiny.obj',''.join(sc(1e-3)+F)); w('huge_off.obj',''.join(sc(100,5000)+F))
w('dupfaces.obj',''.join(V+F+F[:2000])); w('hole.obj',''.join(V+F[3000:])); w('soup.obj',''.join(V+F[::2]))
g=250; w('plane.obj',''.join('v %g %g 0\n'%(i/g,j/g) for j in range(g+1) for i in range(g+1))+''.join('f %d %d %d\nf %d %d %d\n'%(a,a+1,a+g+2,a,a+g+2,a+g+1) for j in range(g) for i in range(g) for a in [j*(g+1)+i+1]))
