"""Original paired compound-eye rig. Coordinates follow the lens, not a second head outline.

Each film starts at eye contact, reaches its button pose, and settles back to eye contact.
No fonts, image textures or vendor assets are needed for the film itself.
"""
import math
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

if __package__:
    from . import headscreen_repertoire as repertoire
else:
    import headscreen_repertoire as repertoire

N, UNIT = 368, 154  # Supersampled local lens surface; u points toward the temple.
LANCZOS = Image.Resampling.LANCZOS
POSTER_FRAME = 34
SCREEN = (800, 480)
EYE_SIZE = 1.20  # Enlarge each aperture about its centre; keep placement and gaze travel.
FACE_ZOOM = 1.20  # Frame the entire expression, including eye spacing, glow and thought bubble.


def ease(t, a, b):
    s = min(1, max(0, (t-a)/(b-a)))
    return s*s*s*(s*(6*s-15)+10)


def hold(t, a, b, c, d):
    return ease(t,a,b)*(1-ease(t,c,d))


def lerp(a,b,x):
    return a+(b-a)*x


def ramp(stops, v):
    for (a,ca),(b,cb) in zip(stops,stops[1:]):
        if v<=b:
            k=max(0,(v-a)/(b-a))
            return tuple(round(lerp(x,y,k)) for x,y in zip(ca,cb))
    return stops[-1][1]


def curve(start, segments):
    pts=[start]
    for x1,y1,x2,y2,x3,y3 in segments:
        x0,y0=pts[-1]
        for j in range(1,19):
            t=j/18; s=1-t
            pts.append((s**3*x0+3*s*s*t*x1+3*s*t*t*x2+t**3*x3,
                        s**3*y0+3*s*s*t*y1+3*s*t*t*y2+t**3*y3))
    return pts


def points(poly, cx=0, cy=0, w=1, h=1):
    return [(round(N/2+UNIT*(cx+u*w)),round(N/2+UNIT*(cy+v*h))) for u,v in poly]


# In local coordinates +u is the temple on both eyes. A near-vertical inner
# cheek and a swept outer corner echo the physical visor, without drawing it.
LENS = curve((-.80,-.52), [
    (-.79,-.85,-.49,-1.02,-.09,-1.02),(.32,-1.02,.71,-.94,.84,-.61),
    (.95,-.31,.92,.23,.70,.56),(.49,.87,.19,1.01,-.14,.97),
    (-.54,.94,-.77,.74,-.81,.40),(-.85,.14,-.84,-.28,-.80,-.52)])
HEART = curve((0,.94), [
    (-.14,.93,-.98,.32,-.98,-.26),(-.98,-.78,-.40,-1.02,0,-.56),
    (.42,-1.03,1,-.76,.98,-.24),(.96,.19,.45,.64,0,.94)])
# Rounded rays with a substantial centre stay readable across the room.
STAR = curve((0,.99), [
    (-.12,1.00,-.18,.47,-.36,.31),(-.56,.13,-.98,.12,-.98,-.015),
    (-.98,-.14,-.52,-.21,-.36,-.36),(-.19,-.52,-.12,-1.03,0,-1.03),
    (.14,-1.02,.21,-.51,.37,-.34),(.53,-.18,.98,-.15,.98,-.01),
    (.98,.12,.52,.19,.36,.34),(.20,.51,.12,1.00,0,.99)])


@lru_cache(maxsize=2)
def emitter(warm):
    # Broad enamel-like emission, not an iris, pupil or painted specular blob.
    stops = ([(-1.2,(255,222,199)),(-.35,(255,165,171)),(.45,(249,103,145)),(1.2,(201,69,128))]
             if warm else [(-1.2,(216,255,246)),(-.42,(152,247,228)),(.40,(76,218,208)),(1.2,(34,155,184))])
    img=Image.new('RGB',(N,N));p=img.load()
    for y in range(N):
        v=(y-N/2)/UNIT
        for x in range(N):
            u=(x-N/2)/UNIT
            p[x,y]=ramp(stops,.82*v+.30*u)
    facets=ImageDraw.Draw(img,'RGBA')
    # One offset row of three adjoining ommatidia. Keep the inner two thirds
    # quiet; no freestanding LEDs that could be mistaken for extra sensors.
    radius=.232
    for u,v,shade in [(.48,.32,0),(.48+1.5*radius,.32-.866*radius,1),
                       (.48+1.5*radius,.32+.866*radius,2)]:
        ring=points([(u+radius*math.cos(k*math.pi/3),v+radius*math.sin(k*math.pi/3))
                      for k in range(6)])
        facets.polygon(ring, fill=[(245,255,251,62),(14,80,112,65),(235,255,254,101)][shade])
        facets.line(ring[2:5], fill=(247,255,248,120),width=2)
    return img


@lru_cache(maxsize=32)
def contour(poly):
    """Corresponding points measured clockwise from the bottom tip of a closed glyph."""
    ring=list(poly[:-1])
    area=sum(a*d-b*c for (a,b),(c,d) in zip(ring,ring[1:]+ring[:1]))
    if area<0: ring.reverse()
    bottom=max(range(len(ring)),key=lambda i:ring[i][1])
    ring=ring[bottom:]+ring[:bottom+1]
    lengths=[0.]
    for a,b in zip(ring,ring[1:]):lengths.append(lengths[-1]+math.dist(a,b))
    j=0;out=[]
    for i in range(96):
        d=lengths[-1]*i/96
        while lengths[j+1]<d:j+=1
        f=(d-lengths[j])/(lengths[j+1]-lengths[j])
        out.append((lerp(ring[j][0],ring[j+1][0],f),lerp(ring[j][1],ring[j+1][1],f)))
    return out


def morph(before,after,weight):
    if weight<=0:return before
    if weight>=1:return after
    return [(lerp(x,u,weight),lerp(y,v,weight))
            for (x,y),(u,v) in zip(contour(tuple(before)),contour(tuple(after)))]


class Beat(NamedTuple):
    gaze: float=0.
    blink: float=0.
    inspect: float=0.
    weight: float=0.   # Neutral to the expression silhouette.
    pulse: float=0.    # Local secondary movement, never a whole-screen flash.


def performance(pose,t,near):
    if pose in repertoire.POSES:
        return Beat(weight=repertoire.act(pose,t,1 if near else -1)[0])
    if pose=='thinking':
        # Glance at the thought bubble: one inquisitive lid, the other eye open.
        look=hold(t,0.,.16,1.33,1.49)
        return Beat(gaze=1.25*look,inspect=look,weight=look)
    if pose=='curious':
        gaze=(hold(t,.36,.63,1.82,2.17)-.107*hold(t,.17,.31,.33,.48)-
              .085*hold(t,2.04,2.17,2.25,2.41))
        return Beat(gaze,hold(t,2.44,2.56,2.57,2.74),hold(t,.68,1.18,1.95,2.52))
    if pose=='wink':
        # A quick two-eye blink, then a slower, right-eye wink with a clear held smile.
        blink=hold(t,.22,.38,.42,.67)
        wink=hold(t,.77,1.12,1.61,2.09)
        open_again=hold(t,1.95,2.12,2.18,2.48)
        return Beat(gaze=-.12*wink,blink=max(blink,.985*wink if near else 0.),
                    weight=wink,pulse=open_again)
    if pose=='starry':
        # The two glints catch the light in sequence, with one smaller answering shimmer.
        clock=t-(.14 if near else 0.)
        lit=hold(clock,.35,.96,1.96,2.53)
        glint=hold(clock,.60,.86,.92,1.19)+.62*hold(clock,1.52,1.74,1.80,2.09)
        return Beat(weight=lit,pulse=glint)
    if pose=='hearts':
        # The emitters themselves inflate and float. Neither the background nor the head moves.
        clock=t-(.07 if near else 0.)
        warm=hold(clock,.34,1.02,2.01,2.61)
        beat=hold(clock,.62,.89,.92,1.20)+.80*hold(clock,1.54,1.80,1.85,2.15)
        return Beat(weight=warm,pulse=beat)
    if pose=='idle_blink':
        # Gentle bilateral blink. Offset the second lid by one native video frame.
        clock=t-(.04 if near else 0.)
        return Beat(blink=.98*hold(clock,.36,.54,.62,.88))
    if pose=='idle_calm':
        # Each 1.4 s pass can repeat: both value and speed meet the resting pose at the seam.
        return Beat(gaze=.21*hold(t,.06,.43,.80,1.35),pulse=.35*hold(t,.18,.62,.73,1.36))
    if pose=='head_touch':
        # Notice the hand, smile with both eyes, then reopen to the same idle pose.
        clock=t-(.04 if near else 0.)
        smile=hold(clock,.24,.66,1.58,2.18)
        return Beat(gaze=-.12*hold(clock,.05,.19,.40,.64),
                    blink=.88*smile,weight=smile,pulse=hold(clock,.60,.85,1.06,1.45))
    raise ValueError("Unknown face: "+pose)


expression_shape = lru_cache(maxsize=None)(repertoire.shape)


def paint_eye(side,pose,beat,t=0.):
    heart=beat.weight if pose=='hearts' else 0.
    star=beat.weight if pose=='starry' else 0.
    smile=beat.weight if pose=='head_touch' else 0.
    outline=morph(LENS,HEART,heart) if heart else morph(LENS,STAR,star)
    if pose in repertoire.POSES and beat.weight:
        plan=repertoire.POSES[pose]
        outline=morph(LENS, expression_shape(plan.left if side<0 else plan.right), beat.weight)
    mask=Image.new('L',(N,N));ImageDraw.Draw(mask).polygon(points(outline),fill=255)

    # Two lids converge on a softly tapered arc: even fully closed, it must
    # survive the size of a head viewed across the exhibit.
    upper=[];lower=[]
    for i in range(65):
        u=-1.2+2.4*i/64
        arc=-.23+.52*u*u-.11*u
        half=.014+.11*max(0,1-(u/.92)**2)
        brow=-1.20 + ((.60+.27*u*u+.09*u)*beat.inspect if side<0 else 0)
        upper.append((u,lerp(brow,arc-half,beat.blink)))
        lower.append((u,lerp(1.16-.13*smile,arc+half,beat.blink)))
    lids=Image.new('L',(N,N));ImageDraw.Draw(lids).polygon(points(upper+lower[::-1]),fill=255)
    mask=ImageChops.multiply(mask,lids)
    eye=Image.blend(emitter(False),emitter(True),heart) if heart else emitter(False).copy()
    if pose=='thinking':
        facets=ImageDraw.Draw(eye,'RGBA')
        for i,(u,v) in enumerate(((.48,.32),(.828,.119),(.828,.521))):
            clock=t-i*.20
            light=hold(clock,.19,.40,.51,.81)
            if light:
                ring=points([(u+.212*math.cos(k*math.pi/3),v+.212*math.sin(k*math.pi/3)) for k in range(6)])
                facets.polygon(ring,fill=(226,255,246,round(215*light)))
    eye.putalpha(mask)
    return eye.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if side<0 else eye


def thought_bubble(screen, scale, t):
    weight = hold(t, 0., .14, 1.34, 1.49)
    if weight <= 0:
        return
    # A thought balloon, not a spinner: readable even when the projector catches a single frame.
    ink = ImageDraw.Draw(screen)
    def box(x, y, w, h):
        cx=screen.width/2 + (x-400)*2*scale
        cy=screen.height/2 + (y-240)*2*scale
        return tuple(round(v) for v in (cx-w*scale,cy-h*scale,cx+w*scale,cy+h*scale))
    def tint(color): return tuple(round(c*weight) for c in color)
    ink.ellipse(box(326,122,12,12),fill=tint((95,196,200)))
    ink.ellipse(box(343,105,19,19),fill=tint((144,240,232)))
    ink.rounded_rectangle(box(415,65,178,72),radius=round(54*scale),
                          fill=tint((15,56,62)),outline=tint((146,242,230)),width=max(1,round(8*scale)))
    for i in range(3):
        beat = (.5+.5*math.cos(math.tau*(t/.92-i/3)))**2
        size = 16+9*beat
        ink.ellipse(box(374+i*41,70-10*beat,size,size),
                    fill=tint(tuple(lerp(a,b,beat) for a,b in zip((94,173,180),(234,255,248)))))


def frame(pose, t=1.42, canvas=SCREEN):
    # Neutral 800x480 placement is relative to active glass, not the entire
    # helmet. No baked panel, camera dots, mouth or reflections on the glass.
    width,height=canvas
    scale=min(width/SCREEN[0],height/SCREEN[1])
    screen=Image.new('RGB',(width*2,height*2))
    for side in (-1,1):
        near=side==1
        b=performance(pose,t,near)
        wink=b.weight if pose=='wink' else 0.
        star=b.weight if pose=='starry' else 0.
        heart=b.weight if pose=='hearts' else 0.
        touch=b.weight if pose=='head_touch' else 0.
        lift=b.inspect*(1 if near else -.40)
        cx=side*166+22*b.gaze
        cy=4-12*lift-5*touch-5*heart*b.pulse-(31*b.weight if pose=='thinking' else 0)
        w=102+4*lift+4*star*b.pulse+5*heart*b.pulse
        h=102+11*lift+5*star+7*heart*b.pulse+2*wink*b.pulse
        tilt=side*(4-5*lift+4*touch-3*heart)
        if pose in repertoire.POSES:
            _,dx,dy,roll,stretch=repertoire.act(pose,t,side)
            cx+=dx;cy+=dy;tilt+=side*roll;h*=stretch
        eye=paint_eye(side,pose,b,t)
        eye=eye.resize((round(2*w*scale*N/UNIT*EYE_SIZE),round(2*h*scale*N/UNIT*EYE_SIZE)),LANCZOS)
        eye=eye.rotate(tilt,Image.Resampling.BICUBIC,expand=True)
        x=round(width+2*cx*scale-eye.width/2); y=round(height+2*cy*scale-eye.height/2)
        # Only local edge spill. The video must disappear into the unlit black visor.
        alpha=eye.getchannel('A')
        spill=tuple(round(lerp(c,d,heart)) for c,d in zip((9,47,50),(55,22,36)))
        screen.paste(spill,(x,y,x+eye.width,y+eye.height),alpha.filter(ImageFilter.GaussianBlur(8*scale)))
        screen.paste(eye,(x,y),alpha)
    if pose in repertoire.POSES:
        repertoire.accents(screen,scale,pose,t)
    if pose == "thinking":
        thought_bubble(screen,scale,t)
    # Crop the supersampled drawing before its only downsample. A shared upper-quarter
    # anchor leaves room for the thought bubble without a jump between expressions.
    view_w, view_h = screen.width / FACE_ZOOM, screen.height / FACE_ZOOM
    left, top = (screen.width - view_w) / 2, (screen.height - view_h) / 4
    return screen.resize(canvas, LANCZOS, box=(left, top, left + view_w, top + view_h))


def study_sheet(output, font=None):
    # This sheet is for selecting poses, not a graphic played on X2.
    candidates=[font,'/System/Library/Fonts/Hiragino Sans GB.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc']
    family=next((str(p) for p in candidates if p and Path(p).is_file()),None)
    if not family: raise ValueError('Use --study-font with a Chinese font to export the pose sheet.')
    def face(size):return ImageFont.truetype(family,size)
    sheet=Image.new('RGB',(960,584),'#071017');d=ImageDraw.Draw(sheet)
    d.text((28,15),'灵犀  /  复眼表情',font=face(22),fill='#e2f6f7')
    d.text((929,22),'01 — 04',anchor='ra',font=face(15),fill='#8bc8cf')
    for j,(key,name) in enumerate([('curious','好奇探头'),('wink','眨眨眼'),('starry','星星眼'),('hearts','爱心泡泡')]):
        x=24+(j%2)*464;y=62+(j//2)*252
        sheet.paste((0,0,0),(x,y,x+448,y+209))
        # Trim only the empty top/bottom bands in this printed layout.
        pic=frame(key).crop((0,55,800,425)).resize((448,207),LANCZOS)
        sheet.paste(pic,(x,y+1))
        d.text((x+7,y+214),f'0{j+1}',font=face(14),fill='#69c1c9')
        d.text((x+42,y+207),name,font=face(22),fill='#dceff0')
    output.parent.mkdir(parents=True,exist_ok=True);sheet.save(output,optimize=True)


def animated_preview(frames, output):
    # Match the MP4 timing while keeping the inline preview compact. Each palette is shared.
    w,h=560,336  # Same display height, now the full 5:3 viewport.
    frames=[im.resize((w,h),LANCZOS) for im in frames[::2]]
    sample=Image.new('RGB',(w*4,h))
    for j,k in enumerate((0,len(frames)//3,len(frames)//2,round(len(frames)*.85))):sample.paste(frames[k],(w*j,0))
    palette=sample.quantize(colors=192)
    gif=[im.quantize(palette=palette,dither=Image.Dither.NONE) for im in frames]
    # GIF timing is in 10 ms ticks. Alternating 80/90 ms avoids drifting from the 3 s film.
    ticks=[10*(round((i+1)*100/12)-round(i*100/12)) for i in range(len(gif))]
    output.parent.mkdir(parents=True,exist_ok=True)
    gif[0].save(output,save_all=True,append_images=gif[1:],duration=ticks,loop=0,optimize=False,disposal=1)
