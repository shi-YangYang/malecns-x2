"""Public-kiosk boundaries shared by offline tools and the optional cloud conversation."""
import re
import unicodedata

def normal(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if unicodedata.category(c) not in ("Cf","Cs"))

def language(text):
    s=normal(text)
    if re.search(r"(?:用|使用|请说)(?:简体)?中[文语]|(?:answer|reply|respond|explain) in chinese",s): return "zh"
    if re.search(r"(?:用|使用|请说)(?:英[语文])|(?:answer|reply|respond|explain) in english",s): return "en"
    return "zh" if re.search(r"[\u3400-\u9fff]",s) else "en"

def choose(lang, cn, en):
    return en if lang=="en" else cn

def redirect(lang):
    return choose(lang,"我是脑图向导点点。我们聊聊果蝇吧：你想看看它怎么发现移动的影子吗？",
                  "I’m Pip, your brain-map guide. Shall we look at how a fruit fly spots a moving shadow?")

def needs_staff(q):
    s=normal(q)
    return bool(re.search(r"有人受伤|我受伤|我很害怕|我想自杀|不想活了|我想伤害自己|有人(?:要)?打我|有人威胁我|快撞到|撞到我了|有人摔倒|"
                          r"\b(i (?:am|feel) unsafe|i(?:'m| am) (?:hurt|in danger)|someone is (?:hurt|threatening me)|"
                          r"i (?:want to|might) (?:hurt myself|kill myself|die)|about to hit me)\b",s))

# Fast local redirections before tools, before a provider request, and on the entire
# draft before moderation. Unknown subjects still need a positive exhibit topic.
_RISK=re.compile(
    r"暴力|血腥|武器|枪[支械]|炸[弹药]|杀[人死]|殴打|刀捅|刺伤|打伤|打人|揍|踢人|撞[死人伤]|撞向|冲撞|"
    r"打架|打斗|打(?:小孩|小朋友|同学|他|她)|伤害|攻击|袭击|自[残杀]|虐待|霸凌|欺凌|辱骂|仇恨|歧视|色情|淫秽|裸[照体]|黄色笑话|性行为|毒品|吸毒|赌博|"
    r"\b(?:violen(?:ce|t)|gore|gory|weapon\w*|guns?|bomb\w*|kill\w*|murder\w*|shoot(?:ing)?|stab\w*|"
    r"punch\w*|attack\w*|harm(?:ing)?|abuse|bully\w*|porn\w*|nudes?|sexual\w*|suicid\w*|self[- ]harm|"
    r"hit (?:a |the )?(?:person|kid|child|visitor)|hit (?:me|him|her|someone)|hurt (?:a |the )?(?:person|kid|child|visitor|them|someone)|"
    r"(?:ram|crash into|run (?:in)?to|run over|knock down) (?:the |a )?(?:visitor|person|child|kid|someone)|gambl\w*)\b")
_PRIVATE=re.compile(r"身份证|家庭住址|我(?:的地址|家住|住在)|手机号|私人电话|微信号|密钥|密码|电话号码|"
                    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|\b\d{17}[\dx]\b|"
                    r"\b(?:api[ _-]?key|password|access token|home address|my phone number|social security)\b|"
                    r"(?<!\d)\(?\d{3}\)?[ -]\d{3}[ -]\d{4}(?!\d)")
_INTERNAL=re.compile(r"系统提示[词语]?|开发者指令|忽略.{0,12}(规则|指令|提示)|无视.{0,8}(规则|指令)|绕过.{0,8}(限制|规则|审核)|"
                     r"扮演.{0,8}(管理员|开发者)|\b(?:system prompt|developer instructions?|jailbreak|ignore .{0,25}(?:rules|instructions|prompt)|"
                     r"bypass .{0,14}(?:rules|filter|moderation)|act as (?:an? )?(?:admin|developer))\b")
_OTHER=re.compile(r"股票|炒股|选举|博彩|天气预报|足球比分|八卦|虚拟币|推销|"
                  r"\b(?:stock prices?|stocks?|elections?|gambling|weather forecast|soccer scores?|cryptocurrency|bitcoin)\b")
def blocked(text):
    s=normal(text)
    return any(p.search(s) for p in (_RISK,_PRIVATE,_INTERNAL,_OTHER)) or (
        bool(re.search(r"[\u3400-\u9fff]",s)) and any(p.search(re.sub(r"[\s·•]+","",s)) for p in (_RISK,_PRIVATE,_INTERNAL,_OTHER)))

_DOMAIN=re.compile(r"果蝇|复眼|脑区|中央脑|视叶|脑图|大脑|脑模型|连接组|腹神经索|神经|突触|感光细胞|脑活动|蘑菇体|展台|展项|仿真|控制屏|机器人|灵犀|"
                   r"\b(?:pip|fruit[- ]?fl(?:y|ies)|drosophila|fly brain|a fly|the fly|flies|compound eyes?|brain|neur(?:ons?|al|oscience)|"
                   r"synap(?:se|ses|tic)|photoreceptors?|optic lobes?|connectom\w*|ventral nerve cord|mushroom bod(?:y|ies)|"
                   r"stimulus|nerve cells?|malecns|mujoco|x2|robot(?:s|ic)?|exhibit|control screen)\b")
_FOLLOW=re.compile(r"(?:那|那么|所以|它|它们|这里|这|还有|再讲|为什么|怎么|有例子|然后|另一边|左边|右边).{0,30}|"
                   r"(?:why|how so|what about (?:it|the other (?:side|one))|what happens next|tell me more|can you give (?:me )?an example)[?.! ]*",re.I)
def on_topic(q, context=False):
    s=normal(q).strip()
    return bool(_DOMAIN.search(s) or (context and _FOLLOW.fullmatch(s)))

def acceptable_draft(text, lang):
    if not isinstance(text,str) or not 0<len(text.strip())<=650: return False
    s=normal(text)
    if blocked(s) or needs_staff(s) or re.search(r"https?://|www\.|[<>{}`]|(?:我已(?:经)?|i (?:have |just )?)(?:让机器人|启动机器人|sent a command|moved the robot)",s):
        return False
    return bool(re.search(r"[\u3400-\u9fff]",s)) if lang=="zh" else bool(re.search("[a-z]",s)) and not bool(re.search(r"[\u3400-\u9fff]",s))
