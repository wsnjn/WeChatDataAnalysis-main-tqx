"""生成 allan 高频聊天记录：以人工剧本为骨架，叠加「直播实时」的高密度对话。

输出 allan_full.py（SCRIPT = 人工骨架 + 生成内容，按时间排序）
"""
import json
import os
import random
import sys
from datetime import datetime, timedelta

sys.path.insert(0, r"D:\weflow\wxedit")
import allan_script as SPINE  # noqa: E402

random.seed(20261122)

# ---------------------------------------------------------------- 语料池
BIG_USERS = ["老陈", "红姐", "夜风", "小林", "阿杰", "军哥", "小胖", "安静", "十七", "老王", "南风", "星星"]
GIFTS = ["火箭", "嘉年华", "抖音一号", "大啤酒", "小心心", "跑车", "熊猫", "热气球", "花束"]
SONGS = ["七里香", "晴天", "真的爱你", "后来", "可可托海的牧羊人", "成都", "模特", "天外来物", "孤勇者", "起风了"]

OP_LIVE = [  # 运营直播中实时指令（{x} 占位）
    "场观 {n}", "在线 {n}", "进房 {n} 了", "停留 {s} 秒了", "粉丝团 {n} 个", "榜单第 {k}",
    "别停 现在人最多", "接话 接话", "喊灯牌", "把这个礼物谢谢了", "别理那个黑粉", "语气软一点",
    "唱{x}", "把{x}唱完", "节奏放慢", "快一点 你在磨蹭", "笑一下 你板着脸", "看镜头",
    "放个音乐歇 40 秒", "喝口水", "福袋开了", "连麦准备好", "下一个连{x}",
    "刚才那句别再说了", "这个大哥是新进来的 招呼一下", "有人问你要微信 别回", "别刷屏",
    "现在转粉率不错", "这波进人抓一下", "再撑十分钟", "十分钟后我让你下", "人开始掉了",
    "稳住 别慌", "你刚才那句很好 再来一次", "讲讲你今天干嘛了", "问他们在干嘛",
    "你把话题抛出去", "别只顾自己说", "念一下榜", "感谢一下新粉丝",
]
HIM_LIVE = [
    "好", "收到", "嗯", "看到了", "知道了", "马上", "我试试", "有点紧张", "嗓子干", "喝口水",
    "刚才谁进来了", "刷了多少", "这大哥叫啥", "听不见 太吵了", "我看不到弹幕", "有点卡",
    "这个我不会", "唱什么来着", "再说一遍", "我尽量", "别催了", "我缓一下", "我唱慢点",
    "这个礼物怎么谢", "我今天状态不好", "嗯嗯", "行", "哈哈", "谢谢{x}", "欢迎{x}",
    "这首歌献给你{x}", "刚那首没唱好", "我重新唱", "我有点累", "还有多久下播", "我饿了",
]
OP_POST = [
    "今天 {v}w 音浪 比昨天{s}",
    "场观 {n} 涨了 {m}",
    "平均停留 {s} 秒 还行",
    "明天 {t} 开播 别忘",
    "今晚复盘我写一下 你早点睡",
    "新高粉 {n} 个",
    "那个{x}加你粉丝团了 记得回关",
    "榜单在 {k} 名",
]
HIM_POST = [
    "累死了", "我嗓子不行了", "今天人挺多", "感觉还行", "我睡了", "谢谢六六", "明天早点播",
    "我吃个面", "饿一天了", "腿都站麻了", "还行吧 我唱错两次", "我明天练一下",
]
OP_CASUAL = [
    "吃了吗", "睡好没", "今天几点起", "昨晚几点睡", "嗓子怎么样", "别熬夜",
    "要不要给你点个外卖", "今天天气不错", "你那下雨没", "记得喝水", "少喝冰的",
    "别老坐着", "起来走动走动", "今天状态看着不错", "你妈打电话没", "你对象还找你没",
]
HIM_CASUAL = [
    "刚起来", "还没吃", "睡到十二点", "吃了 泡面", "嗓子还行", "昨晚三点睡的",
    "不用 我自己点", "外面挺热", "下雨了", "在喝", "知道知道", "刚走了两圈",
    "我妈让我回家", "别提了", "哈哈", "在打游戏", "看剧呢", "躺着呢",
]


EXCHANGES = [  # (运营说, 主播回) —— 成对话对，比单句自然
    ("今天几点起的", "十一点多吧"),
    ("吃了吗", "还没 刚洗完脸"),
    ("今天开播前先练半小时", "练什么"),
    ("练上次那首 你结尾老是跑", "那首太高了"),
    ("那降个调", "行 我试试"),
    ("昨天那个{x}今天又来了", "真的？他昨天说要给我刷火箭"),
    ("他刷了 我看到了", "卧槽 我现在进去感谢"),
    ("别急 等他再刷", "不好吧"),
    ("这叫节奏", "我不太会玩这个"),
    ("你可以的 别老觉得自己不行", "……行吧"),
    ("这周数据比上周好", "好多少"),
    ("涨了 20%", "那还行"),
    ("明天有个连麦 你准备一下", "连谁"),
    ("一个 80w 的 别抢话", "知道了"),
    ("你今晚状态不太对", "没睡好"),
    ("几点睡的", "五点多"),
    ("为什么这么晚", "刷手机"),
    ("以后一点前必须睡", "我试试"),
    ("你最近话变少了", "没什么好说的"),
    ("观众能感觉到 你敷衍他们就走", "我知道"),
    ("不是批评你 是提醒", "嗯"),
    ("今天有人问你是不是有女朋友", "我装没看见"),
    ("回答得对 别给答案", "为什么"),
    ("给答案就有人走", "哦"),
    ("下播后你复盘一下今天的", "复盘什么"),
    ("哪一段掉人 想想为什么", "好"),
    ("这个月能到多少", "看运气"),
    ("不看运气 看你", "那我拼一下"),
    ("别把自己逼垮", "知道了"),
    ("你妈又催你回家了是吧", "嗯 说我不务正业"),
    ("你怎么回的", "没回"),
    ("回一句 别让她担心", "说什么"),
    ("说你在做事 有收入", "她不信"),
    ("发张你直播的截图给她看", "算了"),
    ("今天播得不错 我看到了", "哪里不错"),
    ("后半段互动很自然", "我感觉很尬"),
    ("你觉得尬 观众觉得真", "是吗"),
]

OP_EXTRA = [
    "这个月成本我算了一下 投了 2.3w 引流",
    "别老盯着榜一 榜三榜四才是长期饭票",
    "今天有个品牌问合作 我推了",
    "你这形象适合护肤 不适合吃的",
    "下周给你换套背景",
    "灯光我让人送了一套过去",
    "手机换了吗 还是老的那台",
    "别用手游那套耳机 收音不行",
    "今天这场节奏太快了 观众跟不上",
    "你唱之前先聊两句 不要一上来就唱",
    "有人刷大额 你先别激动 稳住情绪",
    "公屏有黑粉 别理 我这边在屏蔽",
    "你今天是不是没化妆",
    "眉毛再画深一点 上镜好看",
    "衣服换件浅色的",
    "今天有人在公屏要你唱歌单 你接一下",
    "这个月流量池给你打开了",
    "平台活动报名了 周五",
    "我给你排了个连麦矩阵",
    "最近有个新人起得很快 别松懈",
    "你的复播率在涨 是好事",
    "粉丝团今天涨了三百",
    "有个老粉退了 你知道为什么吗",
    "你有没有想过做付费社群",
    "我的建议是先把直播做稳",
    "今晚目标 4w 音浪",
    "做不到也没事 但要试",
    "你今天笑得太少了",
    "观众喜欢你放松的样子",
]

HIM_EXTRA = [
    "我今天状态真的不行",
    "我不知道怎么接话",
    "我怕说错",
    "说错也没事 我说过多少次了",
    "有时候觉得挺没意思的",
    "但不上播更没意思",
    "我今天唱了三首都没唱好",
    "我想休息两天",
    "休不了 我知道",
    "我最近胖了 上镜不好看",
    "我在减肥了",
    "今天吃了两顿 都是泡面",
    "六六你能不能别老盯着我",
    "我不是烦你 我是烦我自己",
    "有时候觉得自己就是个卖笑的",
    "这话别再说了",
    "我知道 我就是说说",
    "今天有个粉丝给我寄了东西",
    "寄的什么",
    "一些吃的 还有封信",
    "你收了？",
    "没有 我退了",
    "退得对",
    "我明天想早点播",
    "几点",
    "七点半",
    "太早了 那个点没人",
    "那就八点",
]

OP_LIVE += [
    "场观掉到 {n} 了 抓一下", "现在在线 {n} 稳住", "有人刷了{g} 快谢", "把{x}请上麦",
    "连麦倒计时 30 秒", "这段别唱歌 聊天", "现在开始讲段子", "把语速放下来",
    "有人问你去哪了 你说刚在忙", "这波人留住了", "刚才那段可以剪成短视频",
    "别一直看屏幕 看镜头", "今天氛围比昨天好", "把粉丝团口号喊一遍",
    "直播间标题改一下", "封面换了没", "现在开始抽福袋", "有人送了{g} 点名感谢",
    "这个人连刷三个 你单独说两句", "现在开始点名互动",
]
HIM_LIVE += [
    "好 我看到了", "这就来", "马上唱", "我聊天吧", "我先谢一下", "谢谢{g}",
    "欢迎{x}进来", "我状态不太行", "给我三十秒", "我缓口气",
    "这首歌献给你{x}", "我换个歌", "我喝口水先",
]

EXCHANGES = EXCHANGES + [
    ("今天效果不错", "比昨天好"),
    ("明天继续保持", "尽量"),
    ("你昨晚三点还在线", "睡不着"),
    ("别熬 你脸都垮了", "我改"),
    ("这月结算出来了吗", "还没"),
    ("出来了 我发你", "好"),
    ("钱到账了 谢了六六", "该你的"),
    ("下个月还这么拼吗", "拼啊"),
    ("你家里人还不理解？", "我妈昨天看了我直播"),
    ("她说什么", "她说我唱歌还行"),
    ("那是好事啊", "我差点哭了"),
]


def emoji_pool():
    """收集本账号已有的表情包 md5（复用，微信能直接显示）。"""
    acc = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f"
    out = []
    for root, _, files in os.walk(os.path.join(acc, "business", "emoticon", "Persist")):
        for f in files:
            p = os.path.join(root, f)
            try:
                out.append((f, os.path.getsize(p)))
            except OSError:
                pass
    for root, _, files in os.walk(os.path.join(acc, "cache")):
        if "Emoticon" not in root:
            continue
        for f in files:
            if f.endswith(".thumb"):
                continue
            p = os.path.join(root, f)
            try:
                out.append((f, os.path.getsize(p)))
            except OSError:
                pass
    return out


EMOJIS = emoji_pool()
IMG_KEYS = [f"IMG{i}" for i in range(1, 31)]


# ---------------------------------------------------------------- 赛事/活动日程
# 依据公开赛制（2026 年度赛：男女分赛道选 10 强 → 合并决赛）安排窗口
CAMPAIGNS = [
    # (开始, 结束, 名称, [运营话术])
    ("2025-09-15", "2025-10-10", "金秋赛", [
        "金秋赛报名开了 我给你报了颜值赛道",
        "金秋赛第一轮今晚开始 冲一下",
        "金秋赛榜单我盯着 你别管 专心播",
        "金秋赛进前 50 了 稳住",
        "金秋赛结束了 咱们拿了赛区 37 名",
        "金秋赛这轮是 24 小时榜 别断播",
        "金秋赛对手在刷票 我们不跟 走自然量",
        "赛区排名掉了一位 今晚追回来",
        "金秋赛海报换上 平台会给推荐位",
    ]),
    ("2025-10-20", "2025-11-30", "年度嘉年华报名/赛道赛", [
        "年度赛报名开了 分男女赛道",
        "年度赛男赛道 先跑资格",
        "年度赛这一轮要进前 20",
        "年度赛赛道前十有红毯",
        "年度赛海报我发你 换封面",
    ]),
    ("2025-12-01", "2026-01-10", "年度决赛", [
        "决赛名单出来了 你在男赛道第 14",
        "决赛这几场我给你排满",
        "决赛拼最后一波 我把资源都给你",
        "红毯名额只有十个",
        "决赛结果出来了 差一点点",
    ]),
    ("2026-07-10", "2026-08-20", "家乡赛", [
        "家乡赛开了 报的是你老家赛区",
        "家乡赛有本地流量扶持",
        "家乡赛打榜 我拉了两个本地商家",
        "家乡赛进了复赛",
    ]),
    ("2026-08-25", "2026-10-15", "金秋赛(第二年)", [
        "金秋赛又来了 这次争前十",
        "金秋赛第一轮稳过",
        "金秋赛这轮对手很强",
        "金秋赛进前十了 有资源包",
        "今年金秋赛是分赛区打 我们在华东",
        "金秋赛榜单更新了 你在第 8",
    ]),
    ("2026-10-15", "2026-11-22", "年度赛(本届)", [
        "年度赛报名开了 还是男女分赛道",
        "年度赛男赛道 现在你排第九",
        "年度赛这一轮定前十",
        "年度赛前十名单快出了",
    ]),
    ("2025-10-25", "2025-11-20", "双11灯牌活动", [
        "灯牌活动开了 冲一下粉丝团",
        "灯牌任务做一下 有流量包",
        "灯牌升级到三级了 不错",
    ]),
    ("2026-05-20", "2026-06-25", "618灯牌活动", [
        "618 灯牌活动 我申请了资源",
        "灯牌任务今天开始 记得喊",
        "灯牌这边涨得不错",
    ]),
    ("2026-02-10", "2026-02-28", "春节活动", [
        "春节活动 平台有红包雨",
        "春节那几场我给你排了",
        "过年期间流量白给 别错过",
    ]),
]

# 生日 / 周年（假设）
BIRTHDAY = ("2026-03-21", [
    "生日快乐 allan",
    "直播间我给你准备了惊喜 别问",
    "生日场我按大场给你排",
    "粉丝团今天涨了 300 多",
])

CALL_REASONS = {
    "morning": ["催他起床准备", "确认今晚开播时间", "灯光怎么调", "新到的补光灯装一下"],
    "afternoon": ["活动报名确认", "和品牌方对接", "连麦时间对一下", "合同的事"],
    "before": ["催开播", "开播前对流程", "提醒换封面", "今天目标说一下"],
    "after": ["复盘今晚数据", "哪段掉人", "明天怎么调", "聊聊心态"],
    "night": ["主播自己打过来闲聊", "他说睡不着", "吐槽黑粉", "聊薪资和分成"],
}


def call_burst(day: datetime):
    """给一天生成 0~3 通电话，全年平均约一天一通。"""
    out = []
    r = random.random()
    n = 0 if r < 0.42 else (1 if r < 0.80 else (2 if r < 0.95 else 3))
    for _ in range(n):
        slot = random.choices(
            [("before", 18, 20), ("after", 23, 23), ("afternoon", 13, 18),
             ("night", 21, 23), ("morning", 9, 12)],
            weights=[3, 3, 2, 2, 1])[0]
        label, h0, h1 = slot
        hh = random.randint(h0, h1)
        mm = random.randint(0, 59)
        t = day.replace(hour=hh, minute=mm, second=random.randint(0, 59))
        roll = random.random()
        if roll < 0.06:
            dur = "未接通"
        elif roll < 0.10:
            dur = "对方已取消"
        else:
            mins = random.choices([random.randint(2, 6), random.randint(7, 15),
                                   random.randint(16, 30), random.randint(31, 55)],
                                  weights=[4, 4, 2, 1])[0]
            dur = f"{mins:02d}:{random.randint(0, 59):02d}"
        who = "me" if random.random() < 0.62 else "him"
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "call", dur))
        # 打完电话常紧跟一句交代
        if random.random() < 0.45 and dur not in ("未接通", "对方已取消"):
            t2 = t + timedelta(seconds=random.randint(40, 300))
            txt = random.choice(["刚说的都记下没", "那就这么定", "你按这个来", "我发你文档",
                                 "别忘了我说的", "嗯 挂了", "早点睡"])
            out.append((t2.strftime("%Y-%m-%d %H:%M:%S"), "me" if who == "him" else "him",
                        "text", txt))
    return out


def campaign_lines(day: datetime, ds: str):
    out = []
    for start, end, name, lines in CAMPAIGNS:
        if start <= ds <= end and random.random() < 0.07:
            t = day.replace(hour=random.choice([11, 14, 16, 19, 20]),
                            minute=random.randint(0, 59), second=random.randint(0, 59))
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "me", "text", random.choice(lines)))
            if random.random() < 0.5:
                t2 = t + timedelta(seconds=random.randint(30, 240))
                out.append((t2.strftime("%Y-%m-%d %H:%M:%S"), "him", "text",
                            random.choice(["收到了", "行", "我看看", "好", "这个我不会弄",
                                           "要准备什么", "嗯嗯", "那就冲"])))
    if ds == BIRTHDAY[0]:
        for i, txt in enumerate(BIRTHDAY[1]):
            t = day.replace(hour=10 + i, minute=random.randint(0, 59), second=0)
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "me" if i % 2 == 0 else "him", "text", txt))
    return out


def pick(lst, **kw):
    s = random.choice(lst)
    return s.format(**kw) if "{" in s else s


def exchange_block(day: datetime):
    """一段有来有回的日常对话（3-6 对）。"""
    out = []
    t = day.replace(hour=random.choice([9, 11, 13, 15, 17, 22, 23]),
                    minute=random.randint(0, 59), second=random.randint(0, 59))
    for _ in range(random.randint(2, 5)):
        a, b = random.choice(EXCHANGES)
        x = random.choice(BIG_USERS)
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "me", "text", a.format(x=x)))
        t += timedelta(seconds=random.randint(15, 120))
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "him", "text", b.format(x=x, g=random.choice(GIFTS))))
        t += timedelta(seconds=random.randint(30, 260))
    return out


def live_session(day: datetime, start_hour: int, minutes: int, big: bool = False):
    """生成一场直播期间的实时对话。"""
    out = []
    t = day.replace(hour=start_hour, minute=random.randint(0, 25), second=random.randint(0, 59))
    # 开播前
    for _ in range(random.randint(2, 5)):
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "me", "text",
                    random.choice(["准备开播吧", "今天{x}要来 好好表现", "灯光调了没", "网测一下",
                                   "今天目标是 {v}w", "状态怎么样"]).format(x=random.choice(BIG_USERS),
                                                                        v=random.randint(3, 12))))
        t += timedelta(seconds=random.randint(20, 90))
    viewers = random.randint(120, 900)
    end = day.replace(hour=start_hour, minute=0) + timedelta(minutes=minutes)
    while t < end:
        r = random.random()
        viewers += random.randint(-25, 60)
        viewers = max(80, viewers)
        if r < 0.55:
            who, pool = "me", OP_LIVE
        elif r < 0.97:
            who, pool = "him", HIM_LIVE
        else:
            who, pool = "him", ["{x}刷了个{g}".format(x=random.choice(BIG_USERS), g=random.choice(GIFTS)),
                                "刚{x}刷了{g}".format(x=random.choice(BIG_USERS), g=random.choice(GIFTS))]
        txt = pick(pool, n=viewers, s=random.randint(18, 190), k=random.randint(1, 30),
                   x=random.choice(BIG_USERS + SONGS), v=random.randint(2, 12), g=random.choice(GIFTS),
                   t=random.choice(["20:00", "20:30", "21:00"]), m=random.randint(100, 2000))
        rr = random.random()
        if rr < 0.10 and EMOJIS:                      # 表情包
            md5, size = random.choice(EMOJIS)
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "emoji", f"{md5}|{size}"))
        elif rr < 0.135:                              # 图片（复用素材库）
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "img", random.choice(IMG_KEYS)))
        else:
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "text", txt))
        t += timedelta(seconds=random.randint(12, 95) if big else random.randint(30, 180))
    # 下播复盘
    for _ in range(random.randint(4, 12)):
        who = random.choice(["me", "him", "him"])
        txt = pick(OP_POST if who == "me" else HIM_POST,
                   v=random.randint(2, 12), s=random.choice(["多了", "少了", "差不多"]),
                   n=random.randint(1800, 9000), m=random.randint(200, 3000), t="20:00",
                   x=random.choice(BIG_USERS), k=random.randint(3, 40))
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "text", txt))
        t += timedelta(seconds=random.randint(30, 200))
    return out


def casual_day(day: datetime, n: int):
    """普通日：零散日常 + 短播。"""
    out = []
    for _ in range(n):
        hour = random.choice([9, 11, 13, 15, 18, 20, 22, 23, 23])
        t = day.replace(hour=hour, minute=random.randint(0, 59), second=random.randint(0, 59))
        r = random.random()
        if r < 0.5:
            who, pool = "me", OP_CASUAL + OP_EXTRA + ["今天播吗", "晚上记得开", "数据我看了"]
        elif r < 0.95:
            who, pool = "him", HIM_CASUAL + HIM_EXTRA + ["播", "播吧", "不想播"]
        else:
            who, pool = random.choice(["me", "him"]), ["在吗", "睡了", "哈哈哈哈哈", "？？"]
        rr = random.random()
        if rr < 0.14 and EMOJIS:
            md5, size = random.choice(EMOJIS)
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "emoji", f"{md5}|{size}"))
        elif rr < 0.20:
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "img", random.choice(IMG_KEYS)))
        else:
            out.append((t.strftime("%Y-%m-%d %H:%M:%S"), who, "text", pick(pool)))
    return out


def contradiction_day(day: datetime):
    """矛盾日：情绪化高频。"""
    out = []
    t = day.replace(hour=22, minute=random.randint(0, 40), second=0)
    pairs = [
        ("你今天后面一小时在干嘛", "我累"),
        ("累可以说 但你坐着不说话", "我不知道说什么"),
        ("观众不是来看你发呆的", "那你上来试试"),
        ("行 你现在是红了 脾气也大了", "我不是这个意思"),
        ("我一天到晚盯着你的数据", "我一天播五个小时"),
        ("谁不辛苦 我三点还在写复盘", "那我不播了"),
        ("你说什么", "我说我不播了"),
        ("冷静一下 明天再说", "我现在就很冷静"),
        ("你要真不播 现在就关 别浪费大家时间", "……"),
        ("对不起", "我也有问题"),
        ("算了 明天照常", "嗯"),
    ]
    for a, b in pairs:
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "me", "text", a))
        t += timedelta(seconds=random.randint(20, 70))
        out.append((t.strftime("%Y-%m-%d %H:%M:%S"), "him", "text", b))
        t += timedelta(seconds=random.randint(15, 120))
    return out


def build():
    script = list(SPINE.SCRIPT)
    spine_days = {x[0][:10] for x in script}
    start = datetime(2025, 9, 13)
    end = datetime(2026, 11, 22)
    day = start
    gen = []
    while day <= end:
        ds = day.strftime("%Y-%m-%d")
        month = day.month
        dom = day.day
        r = random.random()
        heavy = (dom in (11, 12, 25, 31)) or (dom in (13, 14) and month in (11, 12)) or (month == 8 and dom in (14, 15))
        if spine_days.__contains__(ds) and r < 0.45:
            gen += live_session(day, random.choice([19, 20]), random.randint(90, 150), big=True)
        elif heavy:
            gen += live_session(day, random.choice([19, 20]), random.randint(120, 190), big=True)
            gen += exchange_block(day)
        elif r < 0.22:
            gen += live_session(day, random.choice([19, 20, 21]), random.randint(60, 120))
        elif r < 0.72:
            gen += casual_day(day, random.randint(8, 28))
            if random.random() < 0.45:
                gen += exchange_block(day)
        elif r < 0.88:
            gen += casual_day(day, random.randint(3, 8))
        # 其余日期故意留白（一天没话说也是正常的）
        if dom in (3, 18) and r < 0.35:
            gen += contradiction_day(day)
        gen += call_burst(day)                 # 电话：平均一天一通
        gen += campaign_lines(day, ds)         # 赛事/活动节点
        day += timedelta(days=1)
    # 去掉与骨架完全重复的时刻；并裁掉骨架结尾之后的内容，保证收尾干净
    seen = {(x[0], x[3]) for x in script}
    gen = [x for x in gen if (x[0], x[3]) not in seen]
    spine_end = max(x[0] for x in script)
    gen = [x for x in gen if x[0] <= spine_end]
    full = sorted(script + gen, key=lambda x: x[0])
    # 同秒多条时错开 1 秒，保证排序稳定
    out = []
    last = ""
    for item in full:
        ts = item[0]
        if ts <= last:
            t = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") + timedelta(seconds=1)
            ts = t.strftime("%Y-%m-%d %H:%M:%S")
        out.append((ts,) + tuple(item[1:]))
        last = ts
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    full = build()
    path = r"D:\weflow\wxedit\allan_full.py"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('"""自动生成：人工骨架 + 高频直播对话（勿手改）"""\n\nSCRIPT = [\n')
        for item in full:
            fh.write("    " + repr(item) + ",\n")
        fh.write("]\n")
    from collections import Counter
    months = Counter(x[0][:7] for x in full)
    kinds = Counter(x[2] for x in full)
    print(f"生成 {len(full)} 条 -> {path}")
    print("类型:", dict(kinds))
    top = sorted(months.items(), key=lambda x: -x[1])[:6]
    print("最忙月份:", top)
    # 单日最高
    days = Counter(x[0][:10] for x in full)
    print("单日最高:", days.most_common(5))


if __name__ == "__main__":
    main()
