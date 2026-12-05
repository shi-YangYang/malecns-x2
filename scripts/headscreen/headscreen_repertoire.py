"""Acting sheet for Pip's selectable expressions. Distances are relative to the existing visor rig."""
import math
from typing import NamedTuple
from PIL import ImageDraw

TAU = 2 * math.pi


class Pose(NamedTuple):
    left: str
    right: str
    tilt: float = 0.     # Per-eye rotation relative to the resting aperture.
    gaze: float = 0.     # Screen pixels, shared by both eyes.
    lift: float = 0.
    accent: str = ""
    rhythm: str = "hold"


POSES = {
    "joy":      Pose("rainbow","rainbow", 3, 0,-4, "", "buoy"),
    "giggle":   Pose("squint","rainbow",-7,-11,4, "chuckle","giggle"),
    "cheer":    Pose("chevron","chevron",2,0,-7,"rays","hop"),
    "proud":    Pose("half","narrow",-9,14,-9,"glint","nod"),
    "blush":    Pose("shy","shy",5,-12,10,"blush","glance"),
    "cuddle":   Pose("round","round",9,0,3,"catchlight","sway"),
    "fond":     Pose("flower","flower",3,0,-4,"twinkle","buoy"),
    "touched":  Pose("rainbow","shy",6,0,4,"tear","sway"),
    "sad":      Pose("droop","droop",7,-3,18,"","sigh"),
    "teary":    Pose("pool","pool",4,0,9,"drops","drip"),
    "sympathy": Pose("droop","shy",-5,12,3,"brows","nod"),
    "grumpy":   Pose("scowl","scowl",-4,0,6,"puff","sigh"),
    "furious":  Pose("wedge","wedge",-9,0,0,"steam","puff"),
    "serious":  Pose("slit","slit",2,0,-4,"","nod"),
    "puzzled":  Pose("half","round",0,-9,1,"question","cock"),
    "startled": Pose("round","round",-2,0,-7,"alarm","recoil"),
    "sleepy":   Pose("heavy","heavy",5,2,9,"","droop"),
    "nap":      Pose("rest","rest",1,0,14,"zzz","breath"),
    "bored":    Pose("half","half",1,15,5,"trail","glance"),
    "dizzy":    Pose("disc","disc",0,0,2,"spiral","wobble"),
    "peek":     Pose("slit","shy",-4,-13,4,"","peek"),
    "focus":    Pose("narrow","narrow",-3,0,-1,"focus","lean"),
    "mischief": Pose("scowl","rainbow",-7,12,-3,"idea","cock"),
    "pixel":    Pose("pixel","pixel",0,0,2,"pixel","step"),
}


def window(x):
    x = max(0., min(1., x))
    return x*x*(3.-2.*x)


def act(key,t,side):
    """Envelope, gaze, elevation, rotation and vertical squash. Both endpoints rest exactly."""
    p=POSES[key]; r=p.rhythm
    delay=.08 if side>0 and r in ("glance","giggle","cock","peek","drip") else 0.
    a=window((t-.10-delay)/(.33 if r=="recoil" else .58))*window((2.86-t)/.58)
    s=math.sin(TAU*t); c=math.cos(TAU*t)
    x,y,roll,stretch=p.gaze,p.lift,p.tilt,1.
    if r=="buoy": y-=5*math.sin(math.pi*t)
    elif r=="giggle": y+=4*math.sin(2*TAU*t+side*.30)
    elif r=="hop": y-=11*abs(s); stretch+=.08*abs(c)
    elif r=="nod": y+=6*math.sin(1.35*TAU*t)
    elif r=="glance": x+=12*math.sin(.58*TAU*t)
    elif r=="sway": x+=7*math.sin(.55*TAU*t); roll+=2*side*c
    elif r=="sigh": y+=7*window((t-.7)/.9)
    elif r=="drip": stretch+=.04*s
    elif r=="puff": y-=4*s; stretch+=.05*c
    elif r=="cock": y+=side*10; roll+=side*7
    elif r=="recoil": y-=13*math.exp(-((t-.52)/.22)**2); stretch+=.1*math.exp(-((t-.58)/.25)**2)
    elif r=="droop": stretch-=.22*window((t-.8)/.8); y+=6*window((t-.8)/.8)
    elif r=="breath": y+=3*math.sin(.66*TAU*t)
    elif r=="wobble": x+=6*s; y+=4*side*c; roll+=5*side*s
    elif r=="peek": y+=side*11; stretch+=side*.14*math.cos(.62*TAU*t)
    elif r=="lean": x-=side*(8+3*s)
    elif r=="step": x+=9*(window((t-.75)/.18)-2*window((t-1.65)/.18))
    return a,x*a,y*a,roll*a,1+(stretch-1)*a


def shape(name):
    # Closed, non-self-intersecting rings; the existing contour interpolator morphs from the neutral lens.
    if name in ("round","disc","flower"):
        def polar(i):
            t=TAU*i/96; radius=(.83+.13*math.cos(5*t)) if name=="flower" else (.86 if name=="disc" else .90)
            return radius*math.cos(t),radius*math.sin(t)*(1.04 if name=="round" else 1.)
        return tuple(polar(i) for i in range(97))
    if name=="pixel":
        return ((-.88,-.48),(-.64,-.48),(-.64,-.78),(.49,-.78),(.49,-.59),(.83,-.59),(.83,.39),
                (.57,.39),(.57,.72),(-.50,.72),(-.50,.52),(-.88,.52),(-.88,-.48))
    # The two rails meet in rounded tips. Local x points towards the temple on both eyes.
    top=[];bottom=[]
    for i in range(65):
        x=-1+i/32; edge=max(0.,1-x*x)**.48
        centre,thick={
            "rainbow":(-.40+.67*x*x,.20), "squint":(-.01+.47*abs(x)-.18*x,.15),
            "chevron":(-.62+1.00*abs(x),.25), "half":(-.04-.23*x+.14*x*x,.49),
            "narrow":(-.2-.24*x+.11*x*x,.29), "shy":(-.20+.46*x*x+.21*x,.34),
            "droop":(.04+.55*x+.17*x*x,.34), "pool":(.21+.21*x,.69),
            "scowl":(.06-.62*x,.45), "wedge":(.07-.78*x,.30),
            "slit":(-.06-.06*x,.20), "heavy":(.20+.11*x+.10*x*x,.36),
            "rest":(.15-.43*x*x,.13),
        }[name]
        top.append((.89*x,centre-edge*thick));bottom.append((.89*x,centre+edge*thick))
    return tuple(top+bottom[-2:0:-1]+[top[0]])


def accents(screen,scale,key,t):
    """Secondary acting marks, drawn without fonts. All travel stays on the visor glass."""
    p=POSES[key]; mark=p.accent
    if not mark: return
    a,_,_,_,_=act(key,t,1)
    if a<=.002: return
    d=ImageDraw.Draw(screen); unit=2*scale
    def pt(x,y): return (round(screen.width/2+x*unit),round(screen.height/2+y*unit))
    def ink(color): return tuple(round(v*a) for v in color)
    mint=ink((157,248,224)); cool=ink((88,193,210)); peach=ink((246,162,167))
    dark=tuple(round(v*(1-a)) for v in (112,228,211))
    def line(path,col,w=5):
        d.line([pt(x,y) for x,y in path],fill=col,width=max(1,round(w*unit)),joint="curve")
    def dot(x,y,r,col):
        d.ellipse((*pt(x-r,y-r),*pt(x+r,y+r)),fill=col)
    def poly(path,col): d.polygon([pt(x,y) for x,y in path],fill=col)
    def spark(x,y,r,col):
        poly([(x,y-r),(x+r*.29,y-r*.27),(x+r,y),(x+r*.28,y+r*.27),(x,y+r),
              (x-r*.29,y+r*.27),(x-r,y),(x-r*.28,y-r*.27)],col)
    def drop(x,y,r):
        poly([(x,y-1.6*r),(x+.82*r,y-.13*r),(x+r,y+.33*r),(x+.70*r,y+.92*r),
              (x,y+1.10*r),(x-.70*r,y+.92*r),(x-r,y+.33*r),(x-.82*r,y-.13*r)],cool)
    s=math.sin(TAU*t)
    if mark in ("catchlight","spiral","focus","pixel"):
        # Mask gradually: don't paint dark pinpricks onto the neutral face at the seam.
        if a<.12: return
        for side in (-1,1):
            _,gx,dy,_,_=act(key,t,side); x=side*166+gx; y=4+dy
            if mark=="spiral":
                path=[]
                for i in range(96):
                    u=i/95; theta=side*(u*TAU*1.60+t*1.8); r=(3+65*u)*a
                    path.append((x+r*math.cos(theta),y+r*math.sin(theta)))
                line(path,dark,7*a)
            elif mark=="catchlight":
                spark(x-22,y-28,20*a,dark);dot(x+11,y+3,6*a,dark)
            elif mark=="focus":
                dot(x-side*14,y,15*a,dark);dot(x-side*14-3,y-3,3*a,mint)
            else:
                for dx,dy in ((-1,0),(0,-1),(1,0),(0,1)):
                    px=x+dx*17;py=y+dy*17
                    d.rectangle((*pt(px-6*a,py-6*a),*pt(px+6*a,py+6*a)),fill=dark)
        return
    if mark=="blush":
        for side in (-1,1):
            for i in range(3):
                x=side*(220+i*13);line([(x-4,66),(x+3,55)],peach,5)
    elif mark=="question":
        x,y=32,-94; line([(x-15,y-10),(x-12,y-20),(x,y-24),(x+13,y-19),(x+16,y-8),(x+12,y),(x+2,y+7),(x+1,y+15)],mint,6);dot(x+1,y+27,3.7,mint)
    elif mark=="alarm":
        for side in (-1,1):
            x=side*278;line([(x,-96),(x+side*13,-123)],mint);dot(x-side*4,-85,3.4,cool)
    elif mark=="zzz":
        for j,(x,y,r) in enumerate(((181,-82,8),(209,-101,11),(242,-119,14))):
            y+=4*math.sin(1.5*t-j*.65);line([(x-r,y-r),(x+r,y-r),(x-r,y+r),(x+r,y+r)],mint,4)
    elif mark in ("tear","drops"):
        for side in ((-1,) if mark=="tear" else (-1,1)):
            dy=7*math.sin(3*t+side); drop(side*224,102+dy,9 if mark=="tear" else 14)
    elif mark=="chuckle":
        for i in (0,1):line([(-252-i*12,-45),(-261-i*12,-52),(-264-i*12,-62)],cool,4)
    elif mark=="rays":
        for side in (-1,1):
            for j in (0,1,2):
                x=side*(220+j*16);y=-87+j*11;line([(x,y),(x+side*(5+5*j),y-14+2*j)],mint,4)
    elif mark in ("glint","twinkle"):
        for side in ((1,) if mark=="glint" else (-1,1)):
            spark(side*265,-82,14+4*s,mint)
            if mark=="twinkle": spark(side*245,-110,7-2*s,cool)
    elif mark=="brows":
        for side in (-1,1):line([(side*113,-63),(side*131,-75),(side*155,-83)],mint,5)
    elif mark in ("steam","puff"):
        for side in (-1,1):
            if mark=="steam":
                for i in (0,1):
                    x=side*(230+18*i);line([(x+4*math.sin(j*.34+4*t),-87-j*2.4) for j in range(17)],mint,4)
            else:
                x=side*274;line([(x,37),(x+side*10,32),(x+side*15,24)],cool,4)
    elif mark=="trail":
        for j in range(3):dot(-34+j*16,48,3.4+1.4*math.sin(3*t-j),cool)
    elif mark=="idea":
        spark(24,-92,15+2*s,mint);spark(4,-78,6,cool)
