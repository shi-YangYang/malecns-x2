"""Original paired compound-eye rig. Coordinates follow the lens, not a second head outline.

Each film starts at eye contact, reaches its button pose, and settles back to eye contact.
No fonts, image textures or vendor assets are needed for the film itself.
"""
import math
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

N, UNIT = 368, 154  # Supersampled local lens surface; u points toward the temple.
LANCZOS = Image.Resampling.LANCZOS
POSTER_FRAME = 34
SCREEN = (800, 480)
EYE_SCALE = 1.10 * 1.50  # Linear scale relative to the previously installed 1.10 rig.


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


# Flattened inner hinge and round outer temple, like a pair of folded wings.
LENS = curve((-.92,-.44), [
    (-.87,-.86,-.51,-1.015,-.16,-1.035),(.24,-1.075,.67,-.976,.866,-.66),
    (1.13,-.28,1.017,.31,.787,.66),(.54,1.035,.04,1.105,-.31,.91),
    (-.65,.72,-.85,.34,-.922,-.005),(-.96,-.18,-.95,-.32,-.92,-.44)])
PUPIL = curve((-.81,-.68), [
    (-.59,-1.02,.07,-1.16,.49,-.91),(.91,-.66,1.02,-.11,.91,.29),
    (.78,.79,.27,1.07,-.16,1.00),(-.67,.91,-.98,.52,-.97,.04),
    (-.99,-.23,-.94,-.50,-.81,-.68)])
WINDOW = curve((-.96,-.13), [
    (-1,-.62,-.58,-1.05,-.06,-1),(.47,-.96,.94,-.68,.91,-.26),
    (.88,.05,.50,.36,.09,.70),(-.46,1.15,-.96,.62,-.96,-.13)])
HEART = curve((0,.95), [
    (-.19,.88,-1,.29,-1,-.32),(-1,-1.00,-.31,-1.16,0,-.58),
    (.37,-1.15,1,-.98,1,-.37),(1,.16,.47,.64,0,.95)])
STAR = curve((0,-1), [
    (.12,-.28,.19,-.16,.84,-.03),(.24,.08,.17,.27,.035,1),
    (-.11,.34,-.14,.19,-.86,.10),(-.25,-.08,-.14,-.19,0,-1)])


@lru_cache(maxsize=2)
def material(side):
    ice=Image.new('RGB',(N,N));pupil=Image.new('RGB',(N,N))
    surface=ice.load();core=pupil.load()
    color=[(-1.22,(207,255,251)),(-.78,(139,247,250)),(-.28,(72,223,240)),
           (.22,(43,193,225)),(.62,(32,153,204)),(1.20,(29,86,153))]
    for y in range(N):
        v=(y-N/2)/UNIT
        row=ramp(color,v)
        core_row=ramp([(-1.2,(5,16,35)),(-.23,(4,24,47)),(.17,(8,39,68)),(.60,(16,71,109)),(1.2,(23,91,130))],v)
        for x in range(N):
            u=(x-N/2)/UNIT
            window=math.exp(-((u+.32*side)**2/.60+(v+.65)**2/.36))
            kicker=math.exp(-((u-.78)**2/.30+(v-.49)**2/.26))
            surface[x,y]=(min(255,round(row[0]+24*window)),min(255,round(row[1]+8*window-12*kicker)),min(255,round(row[2]+13*kicker)))
            core[x,y]=core_row
    # A broad, translucent studio-light reflection, embedded in the lens rather than
    # outlined around it. Its position stays put while the pupil turns underneath.
    glint=curve((-.65,-.75),[(-.48,-.925,-.15,-1.015,.12,-.90),
                (.18,-.865,.15,-.815,.055,-.83),(-.17,-.88,-.40,-.805,-.57,-.71),
                (-.65,-.665,-.72,-.685,-.65,-.75)])
    ImageDraw.Draw(ice,'RGBA').polygon(points(glint,w=side),fill=(235,255,254,98))
    mask=Image.new('L',(N,N));ImageDraw.Draw(mask).polygon(points(LENS), fill=255)
    # A few broad cells only at the temple. With the gaze at rest the facets almost disappear.
    glazed=ice.copy(); facets=ImageDraw.Draw(glazed,'RGBA')
    cells=[(.51,-.50,0),(.81,-.69,1),(.81,-.33,2),(1.11,-.51,0),
           (.51,-.14,2),(.81,.025,0),(1.11,-.15,1),(.81,.38,1)]
    for u,v,shade in cells:
        verts=[(u+.205*math.cos(k*math.pi/3),v+.205*math.sin(k*math.pi/3)) for k in range(6)]
        pp=points(verts)
        facets.polygon(pp,fill=[(191,254,250,63),(48,142,183,53),(150,247,246,47)][shade])
        facets.line(pp[2:5],fill=(207,255,251,105),width=2)
    return ice,glazed,pupil,mask


@lru_cache(maxsize=4)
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
    weight: float=0.   # Neutral to the approved poster pose.
    pulse: float=0.    # Local secondary movement, never a whole-screen flash.


def performance(pose,t,near):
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
        # Inflate and float inside the lenses. Neither the background nor the head moves.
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


def warm_surface(core,v,weight):
    warm=Image.new('RGB',(N,N));w=ImageDraw.Draw(warm)
    for y in range(N):
        rgb=ramp([(-.9,(75,36,70)),(-.36,(136,50,84)),(.03,(196,68,103)),
                  (.35,(242,113,143)),(.78,(255,176,182))],(y-N/2)/UNIT-v)
        w.line([(0,y),(N,y)],fill=rgb)
    return Image.blend(core,warm,weight)


def paint_eye(side,pose,beat):
    # Iris and corneal glint move under a separate eyelid mask; a wink is not a flattened eyeball.
    ice,glazed,core,hull=material(side)
    gaze,blink,inspect,weight,pulse=beat
    raise_eye=side==1
    heart=weight if pose=='hearts' else 0.
    star=weight if pose=='starry' else 0.
    social=weight if pose=='head_touch' else 0.
    img=Image.blend(ice,glazed,.17+.58*inspect+.37*social+(.20*pulse if pose=='idle_calm' else 0.))
    u=lerp(-.085,-.155,heart)+side*.36*gaze;v=-.035-.075*inspect-.085*heart
    span=.451+.045*star; height=lerp(.61,.52,heart)
    if heart:
        v-=.083*pulse
        span*=1+.16*pulse;height*=1+.12*pulse
    iris=Image.new('L',(N,N))
    ImageDraw.Draw(iris).polygon(points(morph(PUPIL,HEART,heart),u,v,span,height),fill=255)
    optics=img.copy()
    optics.paste(warm_surface(core,v,heart) if heart else core,(0,0),iris)
    d=ImageDraw.Draw(optics,'RGBA')
    if star:
        w=lerp(.148,.34,star)*(1+.23*pulse);h=lerp(.115,.46,star)*(1+.17*pulse)
        d.polygon(points(morph(WINDOW,STAR,star),u-side*lerp(.145,.016,star),
                         v-lerp(.25,0.,star),w,h),fill=(229,255,251,255))
        spark=ease(star,.40,.98)*(1+.32*pulse)
        if spark>0:
            d.polygon(points(STAR,u+(.26+.035*pulse)*side,v-.36-.035*pulse,
                             .094*spark,.122*spark),fill=(137,242,246,255))
    else:
        tint=tuple(round(lerp(a,b,heart)) for a,b in zip((234,255,251),(255,222,228)))
        d.polygon(points(WINDOW,u-side*lerp(.145,.19,heart),v-lerp(.25,.27,heart),
                         lerp(.148,.087,heart),lerp(.115,.054,heart)),fill=tint+(255,))
    if social:
        # Two rose facets at the temple, underneath the lid, never a full-screen flash.
        for i,(x,y) in enumerate(((.72,.08),(.89,-.03))):
            vertices=[(x+.105*math.cos(k*math.pi/3),y+.11*math.sin(k*math.pi/3)) for k in range(6)]
            d.polygon(points(vertices),fill=(255,159+i*25,181+i*15,round(180*social)))
    img=Image.blend(img,optics,1-ease(blink,.46,.93)*(1-.15*social))
    smile=social or (heart if pose=='hearts' else .38*weight if pose=='wink' and side<0 else 0)
    seam=lambda a:lerp(-.11+.38*(a+.06)**2-.11*a, -.20+.62*a*a, social)
    top=[];bottom=[]
    for j in range(67):
        a=-1.2+j*2.4/66
        above=lerp(-1.29,-.83+.34*a*a+.11*a,0 if raise_eye else inspect)
        below=lerp(1.2,.68+.52*a*a,smile)-(.14*inspect if not raise_eye else 0)
        top.append((a,lerp(above,seam(a),blink)))
        bottom.append((a,lerp(below,seam(a)+.015+.095*max(0,1-a*a),blink)))
    shutters=Image.new('L',(N,N))
    ImageDraw.Draw(shutters).polygon(points(top+bottom[::-1]),fill=255)
    aperture=ImageChops.multiply(hull,shutters)
    # Soften the two lid corners without blurring the entire outline.
    if blink<.85 and (smile or inspect):
        aperture=aperture.filter(ImageFilter.GaussianBlur(4)).point(lambda p: max(0,min(255,6*(p-106))))
    # A cut-glass edge, thin enough that the eye still reads as one shape from across the room.
    edge=ImageChops.subtract(aperture,aperture.filter(ImageFilter.MinFilter(3)))
    img.paste((176,255,252),(0,0,N,N),edge.point(lambda p:p*.64))
    img.putalpha(aperture)
    if side<0:img=img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return img


def frame(pose, t=1.42, canvas=SCREEN):
    # Both playback paths use one native canvas; scale the eyes about the screen centre.
    width,height=canvas
    scale=min(width,height)/512*EYE_SCALE
    screen=Image.new('RGB',(2*width,2*height),(0,0,0))
    for side in (-1,1):
        near=side==1;beat=performance(pose,t,near)
        inspect=beat.inspect
        lift=inspect if near else -.39*inspect
        eye=paint_eye(side,pose,beat)
        h=76+18*lift;w=83+(3 if near else -2)*inspect
        tilt=side*(4+(-11 if near else 7)*inspect)
        cx=256+side*94+4*inspect;cy=255+(-8 if near else 4)*inspect
        if pose=='wink':
            tilt+=side*4*beat.weight;cy+=(-2 if near else 1)*beat.weight
            h+=(4 if near else 1)*beat.pulse
        elif pose=='starry':
            h+=(6 if near else 3)*beat.weight
        elif pose=='hearts':
            h-=4*beat.weight;tilt+=side*5*beat.weight
        elif pose=='head_touch':
            cy-=5*beat.weight;tilt+=side*4*beat.weight
        cx=width/2+(cx-256)*scale;cy=height/2+(cy-256)*scale
        w*=scale;h*=scale
        # Render at double output size; the moving edges can cross subpixels without wobble.
        eye=eye.resize((round(2*w*N/UNIT),round(2*h*N/UNIT)),LANCZOS)
        eye=eye.rotate(tilt,Image.Resampling.BICUBIC,expand=True)
        x=round(2*cx-eye.width/2);y=round(2*cy-eye.height/2)
        alpha=eye.getchannel('A')
        screen.paste((9,48,62),(x,y,x+eye.width,y+eye.height),alpha.filter(ImageFilter.GaussianBlur(14)))
        screen.paste(eye,(x,y),alpha)
    return screen.resize(canvas,LANCZOS)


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
