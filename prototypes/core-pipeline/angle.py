import struct,math,sys
b=open(sys.argv[1],'rb').read(); _,_,_,_,nv,nf,nc=struct.unpack_from('<4sIIIQQQ',b); co=struct.unpack_from(f'<{3*nv}f',b,40); o=40+12*nv; off=struct.unpack_from(f'<{nf+1}I',b,o); cv=struct.unpack_from(f'<{nc}I',b,o+4*nf+4)
h=[0]*9;n=0
for i in range(nf):
    f=cv[off[i]:off[i+1]]
    for k in range(len(f)):
        a,c=f[k],f[(k+1)%len(f)]; d=math.degrees(math.atan2(co[3*c+1]-co[3*a+1],co[3*c]-co[3*a]))%90; h[int(d//10)%9]+=1;n+=1
print("edge angle mod 90, share per 10deg bin:",[round(x/n,2) for x in h],"quads",nf)
