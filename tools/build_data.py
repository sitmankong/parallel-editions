#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build bilingual alignment JSON (bead) files from the source EPUBs.
English beads are sliced from source by cut-points (no transcription).
Chinese beads are transcribed, then VERIFIED to concatenate back to source.
"""
import os, re, json, html as H, zipfile

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOK = os.path.join(PROJECT, "book")
OUT = os.path.join(PROJECT, "data")

# (epub file, member path inside the epub) for each chapter we hand-align
EPUB = {
    "od_en": (f"{BOOK}/The Odyssey/ Homer, _ Wilson, Emily - The Odyssey (2017, W. W. Norton & Company) - libgen.li.epub",
              "The_Odyssey_split_014.html"),
    "od_zh": (f"{BOOK}/The Odyssey/Ao De Xiu Ji (Yang Xian Yi Zhon - [(Gu Xi La )] He Ma.epub",
              "index_split_001_split_003.html"),
    "gl_en": (f"{BOOK}/The Gulag Archipelago/(The Gulag Archipelago 1918-1956  1-7) Aleksandr Solzhenitsyn_ Jordan B. Peterson - The Gulag Archipelago (Vintage Classics)-Vintage Digital (2018).epub",
              "OEBPS/part0015.xhtml"),
    "gl_zh": (f"{BOOK}/The Gulag Archipelago/古拉格群岛（上中下）.epub",
              "EPUB/text/ch008.xhtml"),
}

def body(key):
    epub, member = EPUB[key]
    with zipfile.ZipFile(epub) as z:
        raw = z.read(member).decode("utf-8")
    m = re.search(r"<body.*?>(.*)</body>", raw, re.S | re.I)
    return m.group(1) if m else raw

def clean(s):
    s = re.sub(r"<[^>]+>", "", s)
    return H.unescape(s)

def strip_ws(s):
    return re.sub(r"\s+", "", s)

# ---------------------------------------------------------------- Odyssey EN
def wilson_lines():
    b = body("od_en")
    bq = re.findall(r"<blockquote\b[^>]*>.*?</blockquote>", b, re.S)
    out = []
    for x in bq:
        t = clean(x)
        t = re.sub(r"\s{3,}\d+\s*$", "", t)  # strip marginal line numbers
        out.append(t.strip())
    return out

# cut-points: (bead_id, conf, start_line, marker)  marker None => line start (offset 0)
OD_EN_CUTS = [
    ("b1","gold", 0, None),
    ("b2","gold", 3, " the pain"),
    ("b3","gold", 6, " He failed"),
    ("b4","gold", 8, " Now goddess"),
    ("b5","gold", 11, None),
    ("b6","loose",13, "except"),
    ("b7","gold", 14, " Calypso"),
    ("b8","gold", 16, " When the year"),
    ("b9","loose",19, None),
    ("b10","gold",22, None),
    ("b11","gold",26, None),
    ("b12","gold",27, None),
    ("b13","gold",28, " He was thinking"),
    ("b14","gold",32, None),
    ("b15","gold",35, " So Aegisthus"),
    ("b16","gold",39, None),
    ("b17","gold",44, None),
    ("b18","gold",46, None),
    ("b19","gold",48, " Bring death"),
    ("b20","gold",51, None),
    ("b21","gold",57, None),
    ("b22","gold",62, None),
]
OD_EN_END = (66, 0)  # through line 65

def pos(lines, line, marker):
    return (line, 0 if marker is None else lines[line].index(marker))

def slice_text(lines, start, end):
    (la, oa), (lb, ob) = start, end
    if la == lb:
        return lines[la][oa:ob]
    segs = [lines[la][oa:]]
    segs += lines[la + 1:lb]
    if ob > 0:
        segs.append(lines[lb][:ob])
    return "\n".join(segs)

def build_od_en():
    lines = wilson_lines()
    starts = [pos(lines, c[2], c[3]) for c in OD_EN_CUTS]
    ends = starts[1:] + [OD_EN_END]
    beads = {}
    for (bid, conf, _, marker), st, en in zip(OD_EN_CUTS, starts, ends):
        txt = slice_text(lines, st, en)
        if marker is None and bid != "b1":
            txt = "\n" + txt
        beads[bid] = txt
    # verify: concat (all ws stripped) == source lines[0:66]
    got = strip_ws("".join(beads[c[0]] for c in OD_EN_CUTS))
    want = strip_ws("".join(lines[0:66]))
    assert got == want, f"OD_EN mismatch:\n GOT {got[:120]}\nWANT {want[:120]}"
    return beads

# ---------------------------------------------------------------- Odyssey ZH
def yang_paras():
    b = body("od_zh")
    ps = [clean(x).strip() for x in re.findall(r"<p\b[^>]*>.*?</p>", b, re.S)]
    return ps  # ps[1..10]=proem, ps[12]=prose1, ps[13]=prose2

OD_ZH = {
 "b1":"女神啊，给我说那足智多谋的英雄怎样，\n在攻下特罗神京后，又漂游到许多地方，\n看到不少种族的城国，了解到他们心肠；",
 "b2":"\n他心中忍受很多痛苦，在那汪洋大海上，\n争取自己和同伴能保全性命，返回家乡；",
 "b3":"\n他终于救不了他的同伴，虽然这样希望；\n他们由于自己的愚蠢，结果遭遇到死亡；\n那些人真糊涂，他们拿日神的牛来饱飨，\n因此天神就剥夺了他们返回家乡的时光。",
 "b4":"\n天帝的女儿缪刹，请你随便从哪里开讲。",
 # --- prose paragraph p12 (b5..b17) ---
 "b5":"\n\n且说所有其他英雄这时都已离开战争和海洋，逃脱凶险的死亡命运，回到了自己家乡；",
 "b6":"只有奥德修一个，苦苦怀念着归程和他的妻子，",
 "b7":"却被那有魔力的女神卡吕蒲索洞主留在她的山洞里，要他同她成亲；",
 "b8":"但是岁月流转，上天注定奥德修回到伊大嘉岛的一年终于到来，只是他回到亲人中间的时候，还免不了要受些艰难考验。",
 "b9":"天神们都对奥德修表示同情，只有波塞顿还是不停地对这位英雄发泄怒气，一直到他到达陆地上才肯罢休。",
 "b10":"可是这时候波塞顿到远方的埃塞俄比亚人那里去了；那个种族居住在人类最远的地区，分为两部，一部在日落之地，另一部在日出之地。波塞顿去到那里接受牛羊牺牲。",
 "b11":"就当他在席上享受盛宴的时候，",
 "b12":"其他天神都在奥仑波山上，在天帝宙斯宫中聚会。",
 "b13":"这时世人和众神之父在群神当中首先讲了话；他心里想起那材力非凡的埃吉斯陀，被阿加曼农的儿子，威名远扬的奥瑞斯提杀掉的故事，就对大家说道：",
 "b14":"“唉，世人总喜欢埋怨天神，说什么灾祸都是我们降下的；实际上他们总是由于自己糊涂，才遭到注定命运之外的灾祸的。",
 "b15":"当前一个例子就是埃吉斯陀。他违反天命，霸占了阿特留之子的妻子；阿加曼农回家时，埃吉斯陀又把他杀掉；埃吉斯陀很清楚他要遭到凶死；",
 "b16":"这是我们事先警告过他的；我们派遣了眼观千里的斩魔神赫尔墨去警告他，不要谋害阿加曼农，也不要霸占阿加曼农的妻子，因为奥瑞斯提一旦长大成人，怀念乡土，就会去给阿特留之子报仇。",
 "b17":"赫尔墨曾经这样警告过他，可是我们一番好意却说不服埃吉斯陀；他结果还是彻底地付出了代价。”",
 # --- prose paragraph p13 (b18..b22) ---
 "b18":"\n明眸女神雅典娜回答他说道：“我们的父亲，闶阆之子，至高的尊神，埃吉斯陀死了是罪有应得，",
 "b19":"旁的人做出这种事也应该遭到毁灭的；可是我却为多智的奥德修悲伤；他真是命运不好，",
 "b20":"那么多年头离开亲人，留在大海中心、四面是水的一个岛上，受着苦难；那个树木阴森的海岛上住着一位女神；凶暴的阿特拉手擎巨柱，撑着大地和苍穹，所有海洋的深度他都清楚；",
 "b21":"就是阿特拉的女儿留下了那不幸的忧伤的奥德修，不断用甜言蜜语媚惑他，要他忘掉伊大嘉；可是奥德修渴望能够看见故乡升起的炊烟，觉得不如死掉还好些。",
 "b22":"你是主管奥仑波山的天帝，对这件事却毫不动心；奥德修在特罗广野，在阿凯人的船边，不是也给你献过牺牲，使你喜悦么？宙斯啊，你为什么对他这样狠毒啊？”",
}

def build_od_zh():
    ps = yang_paras()
    proem = strip_ws("".join(ps[1:11]))
    assert strip_ws("".join(OD_ZH[b] for b in ["b1","b2","b3","b4"])) == proem, "OD_ZH proem mismatch"
    p12 = strip_ws(ps[12])
    assert strip_ws("".join(OD_ZH[f"b{i}"] for i in range(5,18))) == p12, "OD_ZH p12 mismatch"
    p13 = strip_ws(ps[13])
    assert strip_ws("".join(OD_ZH[f"b{i}"] for i in range(18,23))) == p13, "OD_ZH p13 mismatch"
    return OD_ZH

# ---------------------------------------------------------------- Gulag
def gulag_en_paras():
    b = body("gl_en")
    divs = re.findall(r"<div\b[^>]*>((?:(?!</?div).)*?)</div>", b, re.S)
    paras = [clean(d).strip() for d in divs if clean(d).strip()]
    return paras[2:9]  # skip "Chapter 1","Arrest"; take 7 paragraphs

def gulag_zh_paras():
    b = body("gl_zh")
    ps = [clean(x).strip() for x in re.findall(r"<p\b[^>]*>.*?</p>", b, re.S) if clean(x).strip()]
    return ps[0:7]  # h1 is a separate tag; first <p> is already para 1

GL_EN = {
 "g1":"How do people get to this clandestine Archipelago?",
 "g2":" Hour by hour planes fly there, ships steer their course there, and trains thunder off to it—but all with nary a mark on them to tell of their destination.",
 "g3":" And at ticket windows or at travel bureaus for Soviet or foreign tourists the employees would be astounded if you were to ask for a ticket to go there.",
 "g4":" They know nothing and they’ve never heard of the Archipelago as a whole or of any one of its innumerable islands.",
 "g5":"\n\nThose who go to the Archipelago to administer it get there via the training schools of the Ministry of Internal Affairs.",
 "g6":"\nThose who go there to be guards are conscripted via the military conscription centers.",
 "g7":"\nAnd those who, like you and me, dear reader, go there to die, must get there solely and compulsorily via arrest.",
 "g8":"\n\nArrest! Need it be said that it is a breaking point in your life, a bolt of lightning which has scored a direct hit on you? That it is an unassimilable spiritual earthquake not every person can cope with, as a result of which people often slip into insanity?",
 "g9":"\n\nThe Universe has as many different centers as there are living beings in it. Each of us is a center of the Universe, and that Universe is shattered when they hiss at you: “You are under arrest.”",
 "g10":"\n\nIf you are arrested, can anything else remain unshattered by this cataclysm?",
}
GL_ZH = {
 "g1":"这个神秘的群岛人们是怎样进去的呢？",
 "g2":"到那里，时时刻刻有飞机飞去，船舶开去，火车隆隆驶去——可是它们上面却没有标明目的地的字样。",
 "g3":"售票员也好，苏联旅行社和国际旅行社的经理人员也好，如果你向他们询问到那里去的票子，他们会感到惊异。",
 "g4":"无论整个群岛，还是其无数岛屿中的任何一个，他们都毫无所知，毫无所闻。",
 "g5":"\n\n那些去管理群岛的——通过内务部的学校进入那里。",
 "g6":"\n那些去担任警卫的——通过兵役局征召。",
 "g7":"\n而到那里去死亡的，读者，如像你我之辈，唯一的必经之路，就是通过逮捕。",
 "g8":"\n\n逮捕！！说它是你整个生活的急转剧变？说它是晴天霹雳对你的当头一击？说它是那种并非每人都能习惯并往往会使你失去理智的不可忍受的精神震荡？",
 "g9":"\n\n宇宙中有多少生物，就有多少中心。我们每个人都是宇宙的中心，因此当一个沙哑的声音向你说「你被捕了」，这个时候，天地就崩坼了。",
 "g10":"\n\n如果对你说：你被捕了——那么难道还会有什么东西能在这场地震中保持屹然不动吗？",
}
GL_CONF = {g:"gold" for g in GL_EN}

def build_gulag():
    en = gulag_en_paras(); zh = gulag_zh_paras()
    # verify EN: g1..g4 == en[0]; g5..g10 == en[1..6]
    assert strip_ws("".join(GL_EN[f"g{i}"] for i in range(1,5))) == strip_ws(en[0]), "GL_EN para1 mismatch"
    for k,i in zip(range(5,11), range(1,7)):
        assert strip_ws(GL_EN[f"g{k}"]) == strip_ws(en[i]), f"GL_EN para{i+1} mismatch:\n{GL_EN[f'g{k}']!r}\n{en[i]!r}"
    assert strip_ws("".join(GL_ZH[f"g{i}"] for i in range(1,5))) == strip_ws(zh[0]), "GL_ZH para1 mismatch"
    for k,i in zip(range(5,11), range(1,7)):
        assert strip_ws(GL_ZH[f"g{k}"]) == strip_ws(zh[i]), f"GL_ZH para{i+1} mismatch"
    return GL_EN, GL_ZH, GL_CONF

# ---------------------------------------------------------------- assemble
def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    print("wrote", path)

def main():
    od_en = build_od_en(); od_zh = build_od_zh()
    od_conf = dict(c[1] and (c[0], c[1]) for c in OD_EN_CUTS)  # id->conf from EN cuts
    od_beads = [{"id":c[0], "conf":c[1], "en":od_en[c[0]], "zh":od_zh[c[0]]} for c in OD_EN_CUTS]

    gl_en, gl_zh, gl_conf = build_gulag()
    gl_beads = [{"id":g, "conf":gl_conf[g], "en":gl_en[g], "zh":gl_zh[g]} for g in GL_EN]

    write_json(f"{OUT}/odyssey/book-01.json", {
        "meta":{"book":"odyssey","chapter":"book-01","title":"卷一 · 序诗与开头（宙斯与雅典娜）"},
        "beads":od_beads})
    write_json(f"{OUT}/gulag/part1-ch01.json", {
        "meta":{"book":"gulag","chapter":"part1-ch01","title":"第一部 第一章 · 逮捕（开头）"},
        "beads":gl_beads})

    manifest = {
      "books":[
        {"id":"odyssey","title":"The Odyssey · 奥德赛",
         "left":{"lang":"en","label":"English · Emily Wilson (2017)"},
         "right":{"lang":"zh","label":"中译 · 杨宪益《奥德修纪》"},
         "note":"英诗体 ⟷ 中韵文序诗＋散文（verse↔prose）",
         "chapters":[{"id":"book-01","title":"卷一 · 序诗与开头","file":"odyssey/book-01.json"}]},
        {"id":"gulag","title":"The Gulag Archipelago · 古拉格群岛",
         "left":{"lang":"en","label":"English · Whitney & Willetts 译"},
         "right":{"lang":"zh","label":"中译 · 《古拉格群岛》"},
         "note":"散文 ⟷ 散文，近乎逐句对应（prose↔prose）",
         "chapters":[{"id":"part1-ch01","title":"第一部 第一章 · 逮捕（开头）","file":"gulag/part1-ch01.json"}]},
      ]
    }
    write_json(f"{OUT}/manifest.json", manifest)
    print(f"\nOK ✓  Odyssey {len(od_beads)} beads · Gulag {len(gl_beads)} beads — all concatenation checks passed.")

if __name__ == "__main__":
    main()
