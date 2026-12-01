/* Field notes for the exhibit. Physiological results describe cell types or
 * populations; a bodyId or a skeleton alone does not establish a function. */
const source=(label,href)=>({label,href});
const doi=(label,id)=>source(label,"https://doi.org/"+id);
const typePage=type=>source(type+" 的连接记录","https://reiserlab.org/celltype-explorer-drosophila-male-cns/types/"+type+".html");
const data=source("果蝇脑原始图谱","https://male-cns.janelia.org/download/");
const vision=doi("果蝇视叶图谱","10.1038/s41586-025-08746-0");
const edges=doi("明暗边缘实验","10.1038/nature09545");
const eye=doi("复眼中的运动线索","10.1038/s41586-025-09276-5");
const memory=doi("气味与记忆实验","10.1038/nn.3660");
const compass=doi("果蝇的方向感实验","10.1038/nature14446");
// The source objects stay with the editorial copy, not in the visitor dialog.
const note=(title,...parts)=>({title,paragraphs:parts.filter(p=>typeof p==="string"&&p),sources:parts.filter(p=>p&&typeof p==="object")});

const whole=note("果蝇的脑和腿怎样配合？",
  "两侧的视叶处理眼睛看到的东西，中间是中央脑。顺着脑下方的细束往下看，那是颈连接，通往腹神经索。",
  "果蝇走路时，腹神经索里的细胞接收来自脑和腿的信号，配合运动神经元协调步伐。",data);
const regions={
  vnc:note("六条腿怎样配合走路？","果蝇抬起一条腿，腿上的感觉神经会把位置变化传回来。腹神经索里的细胞把这些消息和脑传来的信号结合起来，帮助六条腿协调运动。",data),
  left:note("左眼看见影子时","一片叶影从左眼前扫过，一排小眼先后变暗。左视叶里，有的细胞对变暗更敏感，有的对变亮更敏感。它们一起为果蝇判断移动方向提供线索。",vision,edges),
  right:note("右眼怎样看出移动？","一条亮边从右眼前划过，先照亮一处，再照亮旁边一处。亮起来的先后顺序，给右视叶里的细胞留下了运动方向的线索。",eye,vision),
  central:note("果蝇转弯后，怎么记得方向？","中央脑里有一圈细胞，活动起来像个小罗盘。果蝇转过身，最活跃的位置也顺着这圈细胞移动。",
    "中央脑里还有一处叫蘑菇体。果蝇闻到熟悉的气味时，这里的细胞会参与唤起过去的经历。",compass,memory),
  projection:note("视觉消息只往里走吗？","视叶里的细胞把视觉消息送进中央脑。也有细胞反过来，把消息从中央脑送回视叶。",vision)
};
const exact={
  L1:note("L1：亮边经过时","黑色背景上，一条白边滑过，原本暗的地方亮了。L1 接过感光细胞的消息，让这一下变化进入追踪亮边的线路。",edges),
  L2:note("L2：暗边经过时","一颗黑球从白墙前掠过，球的前沿让原本亮的地方变暗。L2 把这种变化传给后面的细胞，帮果蝇追踪移动的暗边。",edges),
  Dm6:note("Dm6：会把消息传回去","视叶深处有一层叫髓质。这里的 Dm6 细胞从 L2 收到许多视觉消息，也会把消息传回给 L2。",typePage("Dm6")),
  Dm19:note("Dm19：视觉线路的分岔口","L2 是 Dm19 的主要消息来源。到了 Dm19，消息分头传给不同的伙伴，其中就有 Tm2 和 Dm6。",typePage("Dm19")),
  PS138:note("PS138：连接多个脑区","PS138 的分枝伸向中央脑后部的好几个地方，其中一处叫上后坡。它在这些地方与其他细胞交换消息。",typePage("PS138")),
  LT83:note("LT83：从视叶向外传","LT83 主要从视叶里叫「小叶」的地方接收消息，再把消息传给中央脑里的伙伴。",typePage("LT83")),
  LPLC2:note("有什么正冲过来？","一个小黑点越来越大，边缘向四周撑开，好像有什么正冲过来。比起从眼前横着经过的东西，LPLC2 对这种迎面逼近的画面反应更强。",doi("逼近物体实验","10.1038/nature24626")),
  LC10a:note("跟住移动的小目标","另一只果蝇从眼前走过，LC10a 会对这个移动的小目标作出反应。雄蝇追随雌蝇时，这类细胞对目标的反应会更强。",doi("移动目标追踪实验","10.1038/s41586-021-03714-w"))
};
const photo=note("小眼怎样接住光？","叶子挡住一束光，一颗小眼收到的光就少了。R1–R6 感光细胞把明暗的变化变成电信号，传给下一层细胞。",source("感光细胞的电活动实验","https://pubmed.ncbi.nlm.nih.gov/28870284/"),eye);
const relay=note("视觉消息的第一站","复眼捕捉到明暗变化后，L1 和 L2 接过消息。L1 所在的线路擅长追踪移动的亮边，L2 所在的线路擅长追踪暗边。",edges);
const kenyon=note("肯扬细胞：记住一种气味","两种不同的气味，会唤起蘑菇体里不同的小群细胞。肯扬细胞的这些活动组合，帮助果蝇记住气味和过去的经历。",memory);
const mbon=note("闻到这个味道，要靠近吗？","闻到一种气味时，果蝇先前是找到了食物，还是吃了苦头？蘑菇体的输出细胞把与这些经历有关的消息传出去，影响果蝇靠近还是避开。",doi("记忆怎样影响选择","10.7554/eLife.04580"));

const notesEn = new Map([
  [whole, ["How do the brain and legs work together?", "The optic lobes process what the eyes see. The central brain sits between them. A slender bundle below the brain links it to the ventral nerve cord.", "When a fly walks, cells in the cord combine signals from the brain and legs to help motor neurons coordinate each step."]],
  [regions.vnc, ["How do six legs stay in step?", "When a fly lifts a leg, sensory cells report its new position. The ventral nerve cord combines those updates with signals from the brain."]],
  [regions.left, ["A shadow on the left", "As a shadow passes, neighboring facets of the left eye go dark in sequence. Some cells respond to dimming, others to brightening. Together they give the fly clues about motion."]],
  [regions.right, ["How does the right eye track motion?", "A bright edge lights up one facet and then the next. Cells in the right optic lobe use that timing to tell which way the edge moved."]],
  [regions.central, ["How does a fly keep its bearings?", "A ring of cells acts like a compass. As the fly turns, the most active spot shifts around the ring.", "Another structure, the mushroom body, helps a familiar smell bring back a past experience."]],
  [regions.projection, ["Which way do visual signals travel?", "Some cells carry signals from the optic lobes to the central brain. Others carry feedback in the opposite direction."]],
  [exact.L1, ["L1 · Bright edges", "A moving white edge brightens part of a dark scene. L1 relays that change from photoreceptors to circuits that track bright edges."]],
  [exact.L2, ["L2 · Dark edges", "A black ball crossing a white wall makes each patch darker as its leading edge arrives. L2 relays that change to cells that track dark edges."]],
  [exact.Dm6, ["Dm6 · A return path", "In a layer called the medulla, Dm6 receives many signals from L2 and also sends signals back to L2."]],
  [exact.Dm19, ["Dm19 · A branching path", "L2 supplies much of Dm19’s input. Dm19 sends signals along several paths, including to Tm2 and Dm6."]],
  [exact.PS138, ["PS138 · Linking brain regions", "Its branches reach several areas at the back of the central brain, including the superior posterior slope. There they exchange signals with other cells."]],
  [exact.LT83, ["LT83 · Beyond the optic lobe", "LT83 receives most of its input in the lobula, part of the optic lobe, and passes signals to cells in the central brain."]],
  [exact.LPLC2, ["Is something coming closer?", "A dark dot grows, its edges expanding outward. LPLC2 responds more strongly to this approaching shape than to an object passing across the eye."]],
  [exact.LC10a, ["Tracking a small target", "LC10a responds to small moving objects such as another fly. Its response is stronger when a male fly follows a female."]],
  [photo, ["How does an eye detect light?", "When a leaf blocks the light, less reaches each facet. R1–R6 photoreceptors turn that change into electrical signals for the next cells."]],
  [relay, ["The first visual relay", "L1 and L2 receive changes in brightness from the eye. L1 circuits track moving bright edges; L2 circuits track dark edges."]],
  [kenyon, ["Kenyon cells · Remembering a scent", "Different smells activate different small groups of Kenyon cells in the mushroom body. These patterns help the fly associate a scent with past experience."]],
  [mbon, ["Follow a scent or avoid it?", "Did this smell lead to food or to trouble? Mushroom body output cells carry signals about past experience that influence the fly’s choice."]],
]);

export function guideFor(context={}, lang="zh"){
  const result=fieldNote(context);
  if(lang!=="en")return result;
  const known=notesEn.get(result);
  if(known)return {...result,title:known[0],paragraphs:known.slice(1)};
  const {type,group,superclass,cellClass,partners}=context;
  const who=type?type+" cells":"These cells", cls=superclass||cellClass;
  let title,body;
  if(/^T[45][abcd]$/.test(type)){
    title=type+" · Which way is it moving?";
    body=type+" responds most strongly when a "+(type[1]==="4"?"bright":"dark")+" edge moves in a particular direction. Reverse the motion and the response changes.";
  }else if(group===7&&superclass==="vnc_motor"){title="Signals to muscles";body=who+" carry motor signals from the ventral nerve cord to muscles.";}
  else if(group===7){title="Inside the ventral nerve cord";body=who+" exchange signals with nearby cells and cells in other segments of the cord.";}
  else if(group===2&&cls==="visual_centrifugal"){title="Feedback to the optic lobe";body=who+" carry feedback from the central brain to the optic lobe.";}
  else if(group===2&&cls==="visual_projection"){title="From eye to central brain";body=who+" carry signals processed in the optic lobe to the central brain.";}
  else if(group===2){title="Linking the optic lobe and brain";body=who+" have branches linking the optic lobe and central brain.";}
  else if(group===1){title="Inside the optic lobe";body=who+" connect mainly within the optic lobe, where cells process changes in brightness.";}
  else if(group===0){title="Inside the central brain";body=who+" connect mainly within the central brain. Their branches exchange signals with nearby and distant neurons.";}
  else {title="How do neurons communicate?";body="Neurons pass signals at junctions called synapses. One cell sends a signal and another receives it.";}
  return {...result,title,paragraphs:[body,partners].filter(Boolean)};
}

function fieldNote({kind,region,group,type,cellClass,superclass,partners}={}){
  if(kind==="region")return Object.hasOwn(regions,region)?regions[region]:whole;
  if(kind!=="cell")return whole;
  const t=typeof type==="string"?type.trim():"";
  if(Object.hasOwn(exact,t))return exact[t];
  if(group===3||group===4||t==="R1-R6")return photo;
  if(group===5||group===6)return relay;
  if(/^T[45][abcd]$/.test(t)){
    const contrast=t[1]==="4"?"亮":"暗";
    return note(t+"：朝哪边在动？",`一条${contrast}边从眼前滑过，${t} 对朝某个方向移动的边缘反应更强。同一条边倒过来走，它的反应就不同了。`,eye);
  }
  if(cellClass==="Kenyon_Cell"||/^KC(?:ab|g|a'b')[-_]/.test(t))return kenyon;
  if(cellClass==="MBON"||/^MBON\d/.test(t))return mbon;
  const who=t?t+" 型细胞":"这颗细胞";
  if(group===7)return superclass==="vnc_motor"?
    note("把消息送到肌肉",who+"是运动神经元。它从腹神经索把信号送向肌肉。",partners,data):
    note("在腹神经索里接力",who+"的分枝留在腹神经索里，和附近或其他节段的细胞交换信号。",partners,data);
  if(group===2){
    const cls=superclass||cellClass;
    if(cls==="visual_centrifugal")return note("从中央脑返回视叶",who+"属于视觉反馈细胞。这类细胞在中央脑接过消息，再沿着回程路线送回视叶。",partners,vision);
    if(cls==="visual_projection")return note("从视叶通往中央脑",who+"属于视觉投射细胞。它们把视叶处理过的消息送往中央脑。",partners,vision);
    return note("视叶与中央脑之间",who+"的分枝连接着视叶和中央脑。",partners,vision);
  }
  if(group===1)return note("在视叶里接力",who+"的主要连接在视叶里。在这里，不同的细胞接力处理眼睛送来的明暗变化。",partners,vision,eye);
  if(group===0)return note("在中央脑里传递消息",who+"的主要连接在中央脑里。它通过细小的分枝，和附近或更远的神经元交换消息。",partners,data);
  return note("神经元怎样传递消息？","神经元在叫作「突触」的地方传递消息：一颗细胞发出信号，另一颗接收。",partners,data);
}
