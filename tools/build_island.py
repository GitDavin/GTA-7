#!/usr/bin/env python3
"""Offline island authoring tool. Run explicitly; never called by CMake or the game.
Only Python's standard library is required. Outputs are deterministic for SEED.
"""
import argparse
import bisect
import hashlib
import json
import math
from pathlib import Path
import struct
import zlib

SEED = 731942
# The road mask is a separate, finer grid than the heightfield: at the 6 m
# terrain spacing a narrow mountain road is barely one sample wide, and its edges
# come out as staircase steps rather than as a road.
ROAD_N = 8193
# Kept in step with VehicleModels in src/Game/model_catalog.hpp: every model has
# to appear in the baked map, which tests/island_tests.cpp checks.
VEHICLE_MODELS = 19
N = 1025
STEP = 6.0
HALF = (N - 1) * STEP / 2
SEA = 0.0


def smooth(a, b, x):
    t = max(0., min(1., (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def spline(points, step=6.0):
    """Catmull-Rom through the given control points, sampled every `step` metres.

    Hand-authored roads are a handful of corners, and a corner in a polyline is
    a corner on the ground: the terrain is cut to the segments, so a straight
    road reads as ruled and a bend reads as a crease. Sampling a spline through
    the same corners keeps the authored route and loses the ruled look.
    """
    if len(points) < 3:
        return list(points)
    pts = [points[0]] + list(points) + [points[-1]]
    out = [points[0]]
    for i in range(len(pts) - 3):
        p0, p1, p2, p3 = (tuple(p) for p in pts[i:i + 4])
        length = math.dist((p1[0], p1[2]), (p2[0], p2[2]))
        for k in range(1, max(2, int(length / step)) + 1):
            t = k / max(2, int(length / step))
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * ((2 * p1[c]) + (-p0[c] + p2[c]) * t
                       + (2 * p0[c] - 5 * p1[c] + 4 * p2[c] - p3[c]) * t2
                       + (-p0[c] + 3 * p1[c] - 3 * p2[c] + p3[c]) * t3)
                for c in range(3)))
    return out


def random_at(x, z):
    n = (int(x) * 374761393 + int(z) * 668265263 + SEED * 1447) & 0xffffffff
    n = ((n ^ (n >> 13)) * 1274126177) & 0xffffffff
    return ((n ^ (n >> 16)) & 0xffff) / 32767.5 - 1


def noise(x, z):
    ix, iz = math.floor(x), math.floor(z)
    fx, fz = smooth(0, 1, x - ix), smooth(0, 1, z - iz)
    a = random_at(ix, iz) * (1 - fx) + random_at(ix + 1, iz) * fx
    b = random_at(ix, iz + 1) * (1 - fx) + random_at(ix + 1, iz + 1) * fx
    return a * (1 - fz) + b * fz


def fbm(x, z):
    return sum(noise(x * 2**i, z * 2**i) / 2**i for i in range(5)) / 1.9375


def natural_height(x, z):
    # Two distinct shorelines, broad continental foothills, and an open tidal bay.
    def island(cx, cz, rx, rz):
        u,v=(x-cx)/rx,(z-cz)/rz
        angle=math.atan2(v,u)
        coast=1+.035*math.sin(angle*5)+.022*math.cos(angle*9)
        return 1-smooth(coast-.10,coast+.045,math.hypot(u,v))
    east=island(720,0,1000,2100)
    west=island(-1620+95*math.sin(z/420),-100,1050,2200)
    # Overlapping ridges, saddles and gullies give the Sierra a readable spine
    # instead of a single rounded noise mound. The narrow detail is strongest
    # high on the mountain, leaving the settled foothills gently graded.
    ridge=0
    for cx,cz,rx,rz,peak in [(-2180,-950,310,650,168),(-1910,-1170,330,620,205),
                              (-1660,-1410,300,540,182),(-1370,-1610,290,460,112)]:
        ridge+=peak*math.exp(-((x-cx)**2/rx**2+(z-cz)**2/rz**2))
    crest=smooth(35,155,ridge)
    gullies=abs(fbm(x/75+z/380,z/85-x/420))
    ridged=(1-abs(noise(x/115,z/115)))**2
    mountains=max(0,ridge*(.88+.22*ridged)-crest*(16*gullies+7*abs(noise(x/33,z/55))))
    land=10+3*fbm(x/220,z/220)+mountains
    coverage=max(east,west)
    h=-38*(1-coverage)+land*coverage
    # Wide, gently sloping sand on the Atlantic frontage and a southern cove.
    beach=smooth(1515,1585,x)*(1-smooth(450,1050,abs(z)))
    cove=(1-smooth(110,240,abs(x-1000)))*smooth(1450,1580,z)*(1-smooth(1690,1840,z))
    shore=max(beach,cove)*coverage
    return h*(1-shore)+(2.2+.8*noise(x/90,z/90))*shore


def main(output):
    output.mkdir(parents=True, exist_ok=True)
    records = []
    roads = []
    signal_routes = []
    crossings = []
    junctions = []
    pads = []
    buildings = 0

    def box(x, y, z, sx, sy, sz, color, solid=True, facade=False, yaw=0):
        nonlocal buildings
        buildings += int(facade)
        records.append(('B' if solid else 'D', x, y + sy / 2, z, sx, sy, sz, *color, int(facade), yaw))

    def road(points, width=7, curve=False):
        if curve:
            points = spline(points, 3)
        for a, b in zip(points, points[1:]):
            roads.append((a, b, width))
        junctions.extend(((points[0][0],points[0][2]),(points[-1][0],points[-1][2])))
        return points

    def clear_of_roads(x,z,radius):
        for a,b,width in roads:
            ax,_,az=a;bx,_,bz=b
            length2=(bx-ax)**2+(bz-az)**2
            if not length2: continue
            t=max(0,min(1,((x-ax)*(bx-ax)+(z-az)*(bz-az))/length2))
            if math.hypot(x-ax-t*(bx-ax),z-az-t*(bz-az))<width+radius: return False
        return True

    def marking(x, z, sx, sz, color, yaw=0):
        records.append(('M', x, z, sx, sz, *color, yaw))

    def signal_route(path, width, edge=False):
        signal_routes.append((path,width,edge))

    def tree(x, y, z, size=1):
        # A biome mixture of broadleaf, pine and twisted coastal trees. Size
        # varies independently from the species so groves have real understory
        # and mature crowns rather than equal-height poles.
        seed = (int(x*1000)*73856093 ^ int(z*1000)*19349663) & 0xffffffff
        seed ^= seed >> 16
        seed = (seed * 0x45d9f3b) & 0xffffffff
        seed ^= seed >> 16
        if y > 35:
            variant = (seed % 5) if seed % 7 == 0 else 5 + seed % 4
        elif abs(x) > 650 and y < 18 and (seed >> 12) % 3 == 0:
            variant = 9 + seed % 3
        else:
            variant = seed % 5
        maturity = .68 + ((seed >> 8) % 100) / 100 * .78
        records.append(('T', x, y, z, 7*size*maturity, seed % 360, variant))

    def district(cx, cz, nx, nz, elevation, label, low_rise=False):
        rx,rz=nx*30,nz*30
        # A small center pad protects the named quick-travel location. Street
        # grading supplies the rest; whole-neighborhood terraces look artificial.
        pads.append((cx,cz,12,12,elevation))
        if label=='Downtown':
            # Keep the two flat training blocks used by the patrol and foot
            # collision exercises, embedded in the larger irregular quarter.
            pads.extend([(-90,-30,40,40,8),(30,30,40,40,8)])
            loop=[(-108,8,-56.5),(-63.5,8,-56.5),(-63.5,8,-3.5),
                  (-116.5,8,-3.5),(-116.5,8,-56.5)]
            road(loop,8)
        district_paths=[]
        # Two through streets meet at the district centre. Their endpoints keep
        # the existing regional connectors usable, while bends and unequal
        # spacing break the rectangular outline.
        district_paths.append(spline([(cx-rx,elevation,cz+12),(cx-rx*.52,elevation,cz-15),
                                      (cx,elevation,cz),(cx+rx*.48,elevation,cz+18),
                                      (cx+rx,elevation,cz)],8))
        district_paths.append(spline([(cx,elevation,cz-rz),(cx+19,elevation,cz-rz*.5),
                                      (cx,elevation,cz),(cx-17,elevation,cz+rz*.54),
                                      (cx,elevation,cz+rz)],8))
        # Short secondary lanes branch at varied offsets and leave open green
        # wedges. They join the through streets at their ends.
        for side in (-1,1):
            for fraction in (.42,.78):
                z=cz+side*rz*fraction
                wobble=11*random_at(cx+int(fraction*100),cz+side*19)
                path=spline([(cx-19*side,elevation,z),(cx+side*rx*.30,elevation,z+wobble),
                             (cx+side*rx*.68,elevation,z-13),(cx+side*rx*.91,elevation,z+6)],8)
                district_paths.append(path)
        for index,path in enumerate(district_paths):
            finished=road(path,9 if index<2 else 6,True)
            if index<2:
                signal_route(finished,9)
                crossings.append((finished,cx,cz,9))
        junctions.append((cx,cz))
        # Each plot is independently offset, rotated and sized. Gaps, courtyards,
        # trees and occasional clusters carry the street pattern into the blocks.
        occupied=[]
        step=24 if low_rise else 19
        for gx in range(-int(rx)+16,int(rx)-10,step):
            for gz in range(-int(rz)+16,int(rz)-10,step):
                x=cx+gx+random_at(gx+cx,gz+cz)*step*.32
                z=cz+gz+random_at(gx+cz+47,gz+cx)*step*.34
                if abs(x-cx)>rx-12 or abs(z-cz)>rz-12: continue
                q=random_at(int(x)+83,int(z)-29)
                if q<(-.10 if low_rise else -.32): continue
                if not clear_of_roads(x,z,11): continue
                if math.hypot(x-cx,z-cz)<25: continue
                if label=='Downtown' and ((-132<x<-48 and -72<z<12) or (-12<x<72 and -12<z<72)): continue
                if label=='Garden suburb' and abs(z-840)<24: continue
                if label=='Civic center' and (abs(x+1440)<24 or abs(z-90)<22): continue
                if label=='Ocean hotels' and (abs(x-1170)<23 or abs(z-600)<22): continue
                if label=='Palm residential' and (abs(z+660)<23 or abs(x-750)<23 or abs(z+540)<20): continue
                if label=='Art Deco quarter' and (abs(x-630)<22 or abs(z-90)<20 or abs(z+90)<20): continue
                if any(math.hypot(x-px,z-pz)<18 for px,pz in occupied): continue
                occupied.append((x,z))
                nearest=min((seg for path in district_paths for seg in zip(path,path[1:])),
                            key=lambda ab:(x-(ab[0][0]+ab[1][0])*.5)**2+(z-(ab[0][2]+ab[1][2])*.5)**2)
                a,b=nearest; yaw=math.degrees(math.atan2(b[0]-a[0],b[2]-a[2]))
                yaw+=random_at(int(x),int(z))*9
                sx=11+int((q+1)*5); sz=12+int((1-q)*5)
                radial=1-smooth(45,max(rx,rz)*1.25,math.hypot(x-cx,z-cz))
                h=(5+int((q+1)*4)) if low_rise else int(8+radial*(14+29*smooth(.25,.85,q)))
                if label=='Downtown' and radial>.65 and q>.45: h+=44+int(q*19)
                palette=[(.70,.67,.61),(.77,.71,.63),(.61,.68,.67),(.75,.66,.59),(.59,.61,.58)]
                color=palette[int((q+1)*17)%len(palette)]
                pads.append((x,z,sx*.5+2,sz*.5+2,elevation))
                box(x,elevation,z,sx,h,sz,color,True,True,yaw)
                if q>.1 and not low_rise:
                    box(x,elevation+h,z,sx+.6,.45,sz+.6,(.31,.33,.32),False,False,yaw)
                if q<.2:
                    tree(x+sx*.8,elevation,z+sz*.7,.9)
                if q>.3:
                    prop=int((q+1)*23)%8
                    ph=[5,.9,1,.9,1.3,1,1.5,.7][prop]
                    records.append(('U',x+sx*.75,elevation,z-sz*.7,yaw,ph,prop))
                if len(occupied)%7==0:
                    records.append(('P',.55,.48,.42,1.55,2,x-7,elevation,z-9,x+7,elevation,z+9))
        # Varied verge dressing traces streets instead of block corners.
        for path in district_paths:
            for i in range(3,len(path)-3,5):
                x,y,z=path[i]; a,b=path[i-1],path[i+1]
                d=math.hypot(b[0]-a[0],b[2]-a[2]); dx,dz=(b[2]-a[2])/d,-(b[0]-a[0])/d
                for side in (-1,1):
                    px,pz=x+side*dx*17,z+side*dz*17
                    if clear_of_roads(px,pz,2):
                        records.append(('U',px,y,pz,0,5,0))
                        if i%2: tree(px+side*dx*5,y,pz+side*dz*5,.9)

    landmarks=[]
    def landmark(name,kind,x,y,z):
        landmarks.append({'name':name,'kind':kind,'position':[x,y,z]})
        records.append(('A',kind,x,y,z,name.replace(' ','_')))

    # Smaller, differently proportioned neighborhoods follow the arterial roads.
    # Downtown keeps the original test yard, now at the bay end of the beach island.
    district(0,0,6,6,8,'Downtown')
    district(600,120,5,7,10,'Art Deco quarter')
    district(1140,600,3,6,10,'Ocean hotels')
    district(780,-660,7,4,12,'Palm residential',True)
    district(360,1020,4,3,10,'Marina village',True)
    district(-1440,240,8,5,10,'Civic center')
    district(-1800,840,5,4,12,'Garden suburb',True)
    district(-1260,-420,4,3,16,'Old town',True)
    landmark('Bayfront','spawn',0,8,0)
    landmark('Art Deco quarter','district',630,10,90)
    landmark('Palm residential','district',780,12,-660)
    landmark('Marina village','district',360,10,1020)
    landmark('Garden suburb','district',-1800,12,840)

    # A west-side arterial closes the inherited regional traffic circuit.
    # Its right of way is reserved in the neighboring districts above.
    road([(-1950,12,840),(-1650,12,840)],8)
    road([(-1440,10,390),(-1440,10,90)],8)
    road([(-1440,10,90),(-1680,10,90)],8)
    for points in [[(1140,10,420),(1170,10,420),(1170,10,600),(1230,10,600)],
                   [(990,12,-660),(750,12,-660),(750,12,-540),(780,12,-540)],
                   [(600,10,-90),(630,10,-90),(630,10,90),(750,10,90),(750,10,120)]]:
        road(points,8)

    links=[[(180,8,0),(300,9,30),(450,10,120)],
           [(750,10,120),(900,10,210),(1140,10,420)],
           [(600,10,-90),(640,11,-260),(780,12,-540)],
           [(0,8,180),(30,9,430),(240,10,720),(360,10,930)],
           [(510,10,1020),(740,10,1100),(1140,10,780)],
           [(-1440,10,390),(-1510,11,600),(-1650,12,840)],
           [(-1440,10,90),(-1420,12,-120),(-1260,16,-330)]]
    # Ocean Drive runs along the outer coast; frontage sits on the inland side.
    ocean=spline([(1000,10,-1560),(1270,10,-1140),(1460,10,-600),
                  (1540,10,0),(1490,10,600),(1280,10,1170),(870,10,1650)],12)
    ocean_road=road(ocean,12,True)
    signal_route(ocean_road,12,True)
    links += [[(990,12,-660),(1200,11,-690),(1450,10,-640)],
              [(1230,10,600),(1360,10,620),(1490,10,600)],
              [(1140,10,780),(1250,10,950),(1280,10,1170)]]
    for link in links:
        signal_route(road(link,9,True),9)
    landmark('Ocean Drive','road',1490,10,600)
    landmark('Sunrise Beach','beach',1590,3,250)
    landmark('South Beach','beach',1000,3,1570)
    # Grade-separated decks leave the bay open underneath both crossings.
    for z in (-180,900):
        left,right=-720,-300
        road([(-1260,16 if z<0 else 12,z),(left,18,z)],10)
        road([(right,18,z),(0,8 if z<0 else 10,z)],10)
        if z>0:
            road([(0,10,z),(240,10,960)],9)
            road([(-1800,12,960),(-1650,12,960),(-1260,12,900)],9)
        else:
            road([(-1260,16,-330),(-1260,16,z)],9)
        box((left+right)/2,16.8,z,right-left+12,1.2,24,(.52,.56,.57))
        records.append(('L',11,2,left,18,z,right,18,z))
        for side in (-1,1):
            box((left+right)/2,18,z+side*11.5,right-left,1.1,.5,(.8,.81,.74))
        for x in range(left+60,right,90):
            for side in (-1,1): box(x,-35,z+side*8,5,52,5,(.48,.51,.52))
    landmark('Bay Causeway','bridge',-450,18,-180)

    # Mountain road traverses the lower slopes before climbing in broad switchbacks.
    scenic=spline([(-1260,16,-510),(-1040,35,-700),(-1150,70,-920),
                   (-1450,110,-900),(-1890,145,-850),(-2160,180,-1100),
                   (-2110,210,-1370),(-1830,250,-1470),(-1670,278,-1240)],12)
    road(scenic,7,True)
    pads.append((-1670,-1240,26,24,278))
    landmark('Sierra Lookout','lookout',-1670,278,-1240)
    # A narrower earth trail winds through the forest to a second ridge.
    trail=spline([(-1670,278,-1240),(-1570,270,-1360),(-1500,242,-1520),
                  (-1370,200,-1610),(-1220,160,-1480)],8)
    trail=[(x,natural_height(x,z),z) for x,_,z in trail]
    trail[0]=scenic[-1]
    for i in range(1,len(trail)):
        x,y,z=trail[i]; a=trail[i-1]
        rise=.3*math.hypot(x-a[0],z-a[2])
        trail[i]=(x,max(a[1]-rise,min(a[1]+rise,y)),z)
    road(trail,2)
    landmark('Pine Ridge Trail','trail',-1500,242,-1520)
    landmark('Sierra Forest','forest',-2150,179,-1050)

    # Recognizable civic silhouettes, courtyards, entrance aprons and rooftop signs.
    for name,kind,cx,cz,color in [('Mercy Hospital','hospital',-1120,270,(.86,.86,.77)),
                                 ('Bay Police','police',-1760,240,(.30,.43,.58))]:
        pads.append((cx,cz,62,56,10))
        road([(cx,10,cz-70),(cx,10,cz-44)],8)
        road([(-1200 if cx>-1440 else -1680,10,90),(cx,10,cz-70)],8)
        box(cx,10,cz,100,.16,90,(.58,.59,.57))
        box(cx,10.16,cz+12,54,19,34,color,True,True)
        for side in (-1,1): box(cx+side*36,10.16,cz,16,10,48,color,True,True)
        box(cx,10.16,cz-10,18,4,8,(.18,.35,.38),False)
        if kind=='hospital':
            box(cx,31,cz+12,12,1,3,(.85,.12,.12),False)
            box(cx,31,cz+12,3,1,12,(.85,.12,.12),False)
        else:
            box(cx,29.16,cz+12,8,4,8,(.15,.24,.40),False)
        landmark(name,kind,cx,10.16,cz-32)
    for cx,cz,y in [(1050,-250,11),(-1940,330,11),(420,600,10)]:
        pads.append((cx,cz,75,85,y))
        landmark(('Lagoon Park' if cx==420 else 'Palms Park') if cx>0 else 'Cypress Park','park',cx,y,cz)
        for dx in (-45,-20,20,45):
            for dz in (-55,-25,25,55): tree(cx+dx,y,cz+dz,1.3)
        road([(cx-65,y,cz),(cx+65,y,cz)],2)
        road([(cx,y,cz-75),(cx,y,cz+75)],2)
    neighborhood_links=[[(780,12,-780),(490,12,-950),(180,11,-850),(0,9,-180)],
                        [(-1680,10,90),(-1920,12,-40),(-2240,13,140),(-2250,13,470),(-1950,12,840)],
                        [(510,10,1020),(600,10,1390),(850,10,1450),(960,10,1250),(1160,10,1170),(1280,10,1170)],
                        [(0,8,-180),(100,10,-420),(570,12,-660)],
                        [(450,10,120),(390,10,460),(420,10,600),(240,10,720)],
                        [(-1680,10,240),(-1820,11,330),(-1940,11,330)],
                        [(990,12,-660),(1080,11,-430),(1050,11,-250)]]
    neighborhood_paths=[spline(controls,12) for controls in neighborhood_links]
    for path in neighborhood_paths:
        road(path,7,True)

    for i,(a,b) in enumerate(zip(ocean,ocean[1:])):
        x,y,z=((a[k]+b[k])*.5 for k in range(3))
        length=math.hypot(b[0]-a[0],b[2]-a[2])
        dx,dz=(b[2]-a[2])/length,-(b[0]-a[0])/length
        yaw=math.degrees(math.atan2(b[0]-a[0],b[2]-a[2]))
        box(x,y+.025,z,.18,.02,4,(.9,.78,.36),False,False,yaw)
        for side in (-1,1):
            if clear_of_roads(x+dx*side*16,z+dz*side*16,3):
                box(x+dx*side*16,y,z+dz*side*16,5,.16,length+1,(.68,.67,.60),True,False,yaw)
        if i%4==0 and clear_of_roads(x+dx*18,z+dz*18,1):
            records.append(('U',x+dx*18,y+.16,z+dz*18,yaw,5,0))
    # Coastal palms and distinct pastel hotels along the long strip.
    for i in range(20,len(ocean)-20,3):
        x,y,z=ocean[i]
        px,_,pz=ocean[i-1]; nx,_,nz=ocean[i+1]
        length=math.hypot(nx-px,nz-pz); dx,dz=(nz-pz)/length,-(nx-px)/length
        tree(x+dx*20,y,z+dz*20,1.6)
        bx,bz=x-dx*50,z-dz*50
        if not clear_of_roads(bx,bz,24): continue
        pads.append((bx,bz,24,24,10))
        yaw=math.degrees(math.atan2(dx,dz))
        h=12+((i//3)%5)*5
        box(bx,10,bz,32,h,30,(.76+(i%3)*.06,.62+(i%4)*.06,.63+(i%2)*.12),True,True,yaw)
        box(bx,10+h,bz,34,.6,32,(.88,.85,.74),False,False,yaw)
        box(bx,10+h+.6,bz,22,3,18,(.75,.84,.81),False,False,yaw)
        box(bx+dx*16,13,bz+dz*16,28,.3,3,(.3,.63,.61),False,False,yaw)
    # Preserve the entire vehicle catalog with curbside parking around the districts.
    for i in range(VEHICLE_MODELS):
        records.append(('V',i,90,0,1,-150+i*15,8,3.5))
    # Quiet bridge shoulders provide two extra parked variants without putting
    # non-looping neighborhood avenues into the ambient traffic patrols.
    for z in (-180,900):
        records.append(('V',0,90,0,1,-500,18,z+4))
    for a,b,width in roads: records.append(('L',width,2,*a,*b))

    # Curved low-density streets stitch the engineered districts into the landscape.
    # Lots face their street tangent; gaps become gardens rather than another grid.
    for path in neighborhood_paths:
        for i in range(4,len(path)-4,3):
            x,y,z=path[i]; px,_,pz=path[i-1]; nx,_,nz=path[i+1]
            length=math.hypot(nx-px,nz-pz); dx,dz=(nz-pz)/length,-(nx-px)/length
            yaw=math.degrees(math.atan2(dx,dz))
            for side in (-1,1):
                bx,bz=x+side*dx*32,z+side*dz*32
                # Existing district pads own their lots; preserve intersections.
                if any(abs(bx-cx)<rx+35 and abs(bz-cz)<rz+35 for cx,cz,rx,rz,_ in pads): continue
                if not clear_of_roads(bx,bz,18): continue
                pads.append((bx,bz,15,15,y))
                box(bx,y,bz,16,5+i%4,19,(.72+(i%3)*.07,.66+(i%4)*.04,.57+(i%2)*.12),True,True,yaw)
                box(bx,y+5+i%4,bz,18,.5,21,(.46,.27,.20),False,False,yaw)
                tree(bx+dx*side*15,y,bz+dz*side*15,1.1)
    # Irregular built-up belts fill the spaces between the named quarters.
    # Broad density fields and correlated noise produce blocks, courtyards and
    # green breaks instead of repeating another small rectangular district.
    urban_fields=[(160,-100,560,700,.88),(680,50,650,840,.88),
                  (900,-600,460,480,.62),(600,850,540,490,.55),
                  (-1500,220,600,430,.70),(-1900,710,480,500,.58)]
    for gz in range(-1090,1350,27):
        for gx in range(-2250,1530,27):
            x=gx+12*random_at(gx+91,gz-35)
            z=gz+12*random_at(gx-42,gz+117)
            density=max(weight*math.exp(-(((x-cx)/rx)**2+((z-cz)/rz)**2)*1.5)
                        for cx,cz,rx,rz,weight in urban_fields)
            density*=.70+.34*fbm(x/145,z/145)
            if density<.18 or random_at(gx,gz)>(density*1.7-1): continue
            if any(abs(x-cx)<rx+16 and abs(z-cz)<rz+16 for cx,cz,rx,rz,_ in pads): continue
            if not clear_of_roads(x,z,15): continue
            y=natural_height(x,z)
            if y<6 or y>25: continue
            q=random_at(gx+213,gz-77)
            sx=10+int((q+1)*3); sz=11+int((1-q)*3)
            height=5+int((q+1)*5)
            center=max(0,1-math.hypot(x-250,z)/570)
            if center>.3 and q>.3: height+=int(center*34)
            yaw=random_at(gx-16,gz+83)*24
            palette=[(.65,.64,.59),(.73,.68,.62),(.61,.67,.65),(.78,.72,.65)]
            pads.append((x,z,sx*.5+2,sz*.5+2,y))
            box(x,y,z,sx,height,sz,palette[int((q+1)*13)%4],True,True,yaw)
            if q>.35: box(x,y+height,z,sx+.5,.35,sz+.5,(.34,.35,.33),False,False,yaw)
            if q<-.25: tree(x+sx*.9,y,z+sz*.8,.8)
    # Closed inter-district circuits reuse the exact road splines. Offset copies
    # supply traffic near different portions without activating the entire route.
    western=[*neighborhood_paths[1],(-1650,12,840),*list(reversed(spline(links[5])))[1:],
             (-1440,10,90),(-1680,10,90)]
    nearest=lambda point:min(range(len(ocean)),key=lambda i:math.dist(ocean[i],point))
    coast=list(reversed(ocean[nearest((1450,10,-640)):nearest((1490,10,600))+1]))
    eastern=[*spline(links[1]),(1170,10,420),(1170,10,600),(1230,10,600),
             *spline(links[8])[1:],*coast[1:],*list(reversed(spline(links[7]))),
             (750,12,-660),(750,12,-540),(780,12,-540),
             *list(reversed(spline(links[2])))[1:],(630,10,-90),(630,10,90),(750,10,90),(750,10,120)]
    for route in (western,eastern):
        # Avoid zero-length closing segments while preserving the shared path.
        route=[p for i,p in enumerate(route) if i==0 or math.dist(p,route[i-1])>.01]
        if math.dist(route[0],route[-1])<.01: route.pop()
        for fraction in (0,.25,.5):
            index=int(len(route)*fraction); shifted=route[index:]+route[:index]
            a,b=shifted[:2];yaw=math.degrees(math.atan2(b[0]-a[0],b[2]-a[2]))
            records.append(('V',0,yaw,7,len(shifted),*(v for p in shifted for v in p)))
    pad_cells={}
    for pad in pads:
        cx,cz,rx,rz,_=pad
        for gz in range(math.floor((cz-rz-42)/128),math.floor((cz+rz+42)/128)+1):
            for gx in range(math.floor((cx-rx-42)/128),math.floor((cx+rx+42)/128)+1):
                pad_cells.setdefault((gx,gz),[]).append(pad)
    print('Sampling fractal heightmap and shaping terraces...', flush=True)
    heights = []
    for j in range(N):
        z = j*STEP-HALF
        for i in range(N):
            x = i*STEP-HALF
            h = natural_height(x,z)
            for cx,cz,rx,rz,y in pad_cells.get((math.floor(x/128),math.floor(z/128)),[]):
                d = max(abs(x-cx)-rx,abs(z-cz)-rz)
                influence = 1-smooth(0,42,d)
                h = h*(1-influence)+y*influence
            heights.append(h)
    masks = [0.]*(N*N)
    road_step = (N-1)*STEP/(ROAD_N-1)
    fine = bytearray(ROAD_N*ROAD_N)
    # Rasterize only each road's local bounding rectangle, keeping baking cheap.
    for a,b,width in roads:
        ax,ay,az = a; bx,by,bz = b
        length2 = (bx-ax)**2+(bz-az)**2
        reach = width+(70 if max(ay,by)>40 else 24)
        imin=max(0,math.floor((min(ax,bx)-reach+HALF)/STEP)); imax=min(N-1,math.ceil((max(ax,bx)+reach+HALF)/STEP))
        jmin=max(0,math.floor((min(az,bz)-reach+HALF)/STEP)); jmax=min(N-1,math.ceil((max(az,bz)+reach+HALF)/STEP))
        for j in range(jmin,jmax+1):
            for i in range(imin,imax+1):
                x,z=i*STEP-HALF,j*STEP-HALF
                t=max(0,min(1,((x-ax)*(bx-ax)+(z-az)*(bz-az))/length2))
                d=math.hypot(x-ax-t*(bx-ax),z-az-t*(bz-az))
                influence=1-smooth(width+4,reach,d)
                k=j*N+i
                heights[k]=heights[k]*(1-influence)+(ay+t*(by-ay))*influence
                masks[k]=max(masks[k],1-smooth(width-1,width+1,d))
        # Same rasterization again on the fine grid, which is what gets drawn.
        fmin=max(0,math.floor((min(ax,bx)-reach+HALF)/road_step)); fmax=min(ROAD_N-1,math.ceil((max(ax,bx)+reach+HALF)/road_step))
        gmin=max(0,math.floor((min(az,bz)-reach+HALF)/road_step)); gmax=min(ROAD_N-1,math.ceil((max(az,bz)+reach+HALF)/road_step))
        for g in range(gmin,gmax+1):
            row=g*ROAD_N
            z=g*road_step-HALF
            for f in range(fmin,fmax+1):
                x=f*road_step-HALF
                t=max(0,min(1,((x-ax)*(bx-ax)+(z-az)*(bz-az))/length2))
                d=math.hypot(x-ax-t*(bx-ax),z-az-t*(bz-az))
                value=int((145 if width<=2 else 255)*(1-smooth(width-1.2,width+1.2,d)))
                if value>fine[row+f]: fine[row+f]=value
    # Lay paint out from arc length on the same finished paths used to cut the
    # asphalt. Fixed world-axis rectangles wander off a curved approach, while
    # per-segment dashes restart their pattern and collide at junctions.
    def painted_road(x,z):
        i=round((x+HALF)/road_step);j=round((z+HALF)/road_step)
        return 0<=i<ROAD_N and 0<=j<ROAD_N and fine[j*ROAD_N+i]>=205

    def paint_fits(x,z,sx,sz,yaw):
        angle=math.radians(yaw);c,s=math.cos(angle),math.sin(angle)
        for u in (-.5,0,.5):
            for v in (-.5,0,.5):
                px=x+c*u*sx+s*v*sz
                pz=z-s*u*sx+c*v*sz
                if not painted_road(px,pz): return False
        return True

    def close_to_junction(x,z,radius):
        return any((x-jx)**2+(z-jz)**2<radius*radius for jx,jz in junctions)

    def route_sampler(path):
        lengths=[0.]
        for a,b in zip(path,path[1:]):
            lengths.append(lengths[-1]+math.hypot(b[0]-a[0],b[2]-a[2]))
        def sample(distance):
            distance=max(0.,min(lengths[-1],distance))
            index=min(len(path)-2,max(0,bisect.bisect_right(lengths,distance)-1))
            a,b=path[index:index+2]
            length=max(.0001,lengths[index+1]-lengths[index])
            t=(distance-lengths[index])/length
            x=a[0]+(b[0]-a[0])*t;z=a[2]+(b[2]-a[2])*t
            dx=(b[0]-a[0])/length;dz=(b[2]-a[2])/length
            return x,z,dx,dz
        return lengths,sample

    for path,cx,cz,width in crossings:
        lengths,sample=route_sampler(path)
        center=min(range(len(path)),key=lambda i:(path[i][0]-cx)**2+(path[i][2]-cz)**2)
        for side in (-1,1):
            distance=lengths[center]+side*(width+10)
            if distance<2 or distance>lengths[-1]-2: continue
            x,z,dx,dz=sample(distance)
            yaw=math.degrees(math.atan2(dx,dz))
            nx,nz=dz,-dx
            bars=[(x+nx*lane*1.65,z+nz*lane*1.65) for lane in range(-4,5)]
            if all(paint_fits(px,pz,.85,2.25,yaw) for px,pz in bars):
                for px,pz in bars: marking(px,pz,.85,2.25,(.87,.87,.81),yaw)

    for path,width,edge in signal_routes:
        lengths,sample=route_sampler(path)
        total=lengths[-1]
        for start in range(0,int(total),12):
            end=min(total,start+4)
            if end-start<1: continue
            ax,az,_,_=sample(start);bx,bz,_,_=sample(end)
            length=math.hypot(bx-ax,bz-az)
            if length<1: continue
            x,z=(ax+bx)*.5,(az+bz)*.5
            if close_to_junction(x,z,width+15): continue
            yaw=math.degrees(math.atan2(bx-ax,bz-az))
            if paint_fits(x,z,.28,length,yaw):
                marking(x,z,.28,length,(.86,.73,.36),yaw)
        if edge:
            for start in range(0,int(total),3):
                end=min(total,start+3)
                if end-start<1: continue
                ax,az,_,_=sample(start);bx,bz,_,_=sample(end)
                length=math.hypot(bx-ax,bz-az)
                if length<1: continue
                x,z=(ax+bx)*.5,(az+bz)*.5
                if close_to_junction(x,z,width+5): continue
                dx,dz=(bx-ax)/length,(bz-az)/length
                nx,nz=dz,-dx
                yaw=math.degrees(math.atan2(dx,dz))
                for side in (-1,1):
                    px=x+side*nx*(width-1.8);pz=z+side*nz*(width-1.8)
                    if paint_fits(px,pz,.18,length,yaw):
                        marking(px,pz,.18,length,(.78,.79,.72),yaw)
    # Scatter natural vegetation away from roads, terrace edges and the shoreline.
    for cell_z in range(-2220,2221,16):
        for cell_x in range(-2680,1701,16):
            grove=fbm(cell_x/180,cell_z/180)
            if random_at(cell_x,cell_z) < (-.38 if cell_x<-900 and cell_z<-550 else .45)-grove*.18: continue
            x=cell_x+random_at(cell_x+31,cell_z)*7
            z=cell_z+random_at(cell_x,cell_z+57)*7
            if any(abs(x-cx)<rx+25 and abs(z-cz)<rz+25 for cx,cz,rx,rz,y in pads): continue
            i,j=round((x+HALF)/STEP),round((z+HALF)/STEP); k=j*N+i
            h=heights[k]
            if h<4 or h>290 or masks[k]>.01: continue
            if max(masks[k-2],masks[k+2],masks[k-2*N],masks[k+2*N])>.01: continue
            slope=math.hypot(heights[k+1]-heights[k-1],heights[k+N]-heights[k-N])/(2*STEP)
            # Highland trees occupy sheltered shelves and valleys. Exposed
            # ridges and steep faces remain visibly rocky at every LOD.
            limit=.62-smooth(65,230,h)*.38+grove*.08
            if slope>limit or (h>115 and random_at(cell_x+71,cell_z-29)<smooth(115,280,h)*.72): continue
            tree(i*STEP-HALF,h,j*STEP-HALF,(2.15 if h>45 else 1.3)+random_at(z,x)*.35)
    # Mature groves occupy sheltered shelves of the Sierra. The scenic road
    # passes through several of these, while adjacent cliffs stay bare.
    groves=[(-2150,-1080,245,220),(-1860,-850,255,210),(-1650,-840,230,185)]
    for cell_z in range(-1370,-560,11):
        for cell_x in range(-2470,-1380,11):
            x=cell_x+random_at(cell_x+9,cell_z)*4
            z=cell_z+random_at(cell_x,cell_z-17)*4
            cover=max(math.exp(-(((x-cx)/rx)**2+((z-cz)/rz)**2)*1.6)
                      for cx,cz,rx,rz in groves)
            if cover<.28 or random_at(cell_x-11,cell_z+31)>cover*.9-.25: continue
            i,j=round((x+HALF)/STEP),round((z+HALF)/STEP);k=j*N+i
            h=heights[k]
            if h<45 or h>245 or masks[k]>.01: continue
            slope=math.hypot(heights[k+1]-heights[k-1],heights[k+N]-heights[k-N])/(2*STEP)
            if slope>.52 or not clear_of_roads(x,z,4): continue
            if any(abs(x-cx)<rx+18 and abs(z-cz)<rz+18 for cx,cz,rx,rz,_ in pads): continue
            tree(x,h,z,1.25+(.75+.75*random_at(cell_x+47,cell_z-37))*cover)
    def baked_height(x,z):
        gx,gz=(x+HALF)/STEP,(z+HALF)/STEP
        ix,iz=min(N-2,int(gx)),min(N-2,int(gz))
        u,v=gx-ix,gz-iz
        a,b=heights[iz*N+ix],heights[iz*N+ix+1]
        c,d=heights[(iz+1)*N+ix],heights[(iz+1)*N+ix+1]
        return a+u*(b-a)+v*(c-a) if u+v<=1 else d+(1-u)*(c-d)+(1-v)*(b-d)
    # Earthworks may move a verge after it was dressed. Ground vegetation and
    # props against the final surface, and leave a clear shoulder on every road.
    road_cells={}
    for segment in [(r[3:6],r[6:9],r[1]) for r in records if r[0]=='L']:
        a,b,width=segment
        reach=width+4
        for gz in range(math.floor((min(a[2],b[2])-reach)/128),math.floor((max(a[2],b[2])+reach)/128)+1):
            for gx in range(math.floor((min(a[0],b[0])-reach)/128),math.floor((max(a[0],b[0])+reach)/128)+1):
                road_cells.setdefault((gx,gz),[]).append(segment)
    all_roads=roads
    platforms=[r for r in records if r[0]=='B' and r[5]<.3]
    grounded=[]
    for record in records:
        if record[0] not in ('T','U'): grounded.append(record);continue
        values=list(record);x,z=values[1],values[3]
        roads=road_cells.get((math.floor(x/128),math.floor(z/128)),[])
        if not clear_of_roads(x,z,2 if record[0]=='T' else 3): continue
        y=baked_height(x,z)
        for slab in platforms:
            if abs(x-slab[1])<slab[4]/2 and abs(z-slab[3])<slab[6]/2:
                y=max(y,slab[2]+slab[5]/2)
        values[2]=y
        grounded.append(tuple(values))
    records=grounded
    roads=all_roads
    # Routes retain bridge/sidewalk elevations, but never start below a sampled slope.
    vehicle_variant = 0
    for index,record in enumerate(records):
        if record[0] not in ('V','P'): continue
        values=list(record)
        if record[0] == 'V':
            values[1] = vehicle_variant % VEHICLE_MODELS
            vehicle_variant += 1
        start=5 if record[0]=='V' else 6
        for k in range(start,len(values),3):
            values[k+1]=max(values[k+1],baked_height(values[k],values[k+2]))
        records[index]=tuple(values)
    blob=b'STAISL2\n'+struct.pack('<Ifff',N,STEP,SEA,float(SEED))
    blob+=struct.pack('<%sf'%len(heights),*heights)+struct.pack('<%sf'%len(masks),*masks)
    # Fine road coverage, one byte per sample, after the two float grids.
    blob+=struct.pack('<I',ROAD_N)+bytes(fine)
    (output/'island.bin').write_bytes(blob)
    scene='STA_SCENE 3\n'+'\n'.join(' '.join(str(round(v,4)) if isinstance(v,float) else str(v) for v in r) for r in records)+'\n'
    (output/'island.scene').write_text(scene)
    # Lossless overview PNG, made from the same baked height and road data.
    footprints={}
    for r in records:
        if r[0]!='B' or (not r[10] and r[4]<100): continue
        _,x,y,z,sx,sy,sz,*_=r
        for j in range(max(0,int((z-sz/2+HALF)/STEP)),min(N,int((z+sz/2+HALF)/STEP)+1)):
            for i in range(max(0,int((x-sx/2+HALF)/STEP)),min(N,int((x+sx/2+HALF)/STEP)+1)):
                footprints[j*N+i]=(165,166,147)
    scan=bytearray()
    for j in range(N):
        scan.append(0)
        for i in range(N):
            k=j*N+i; h=heights[k]; r=masks[k]
            if h<0: c=(24,65+int(max(-30,h)+30),103+int(max(-30,h)+30))
            elif h<3: c=(184,172,126)
            else: c=(int(62+h*.5),int(103+h*.3),int(64+h*.48))
            if r>.3: c=(94,100,103)
            if k in footprints: c=footprints[k]
            scan.extend(max(0,min(255,v)) for v in c)
    def chunk(name,data): return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data)&0xffffffff)
    png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',N,N,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(scan,9))+chunk(b'IEND',b'')
    (output/'island-overview.png').write_bytes(png)
    manifest={'version':3,'seed':SEED,'grid':N,'spacing_metres':STEP,'extent_metres':HALF*2,'sea_level':SEA,
              'height_range':[min(heights),max(heights)],'road_mask_grid':ROAD_N,'buildings':buildings,'scene_records':len(records),
              'vehicles':sum(r[0]=='V' for r in records),'pedestrians':sum(r[0]=='P' for r in records),
              'road_segments':sum(r[0]=='L' for r in records),
              'name':'Twin Palms','landmarks':landmarks,
              'sha256':{name:hashlib.sha256((output/name).read_bytes()).hexdigest() for name in ('island.bin','island.scene','island-overview.png')}}
    (output/'island.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path(__file__).resolve().parents[1]/'resources/maps')
    main(parser.parse_args().output)
