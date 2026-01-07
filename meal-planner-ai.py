import os
import json
import re
import requests
import streamlit as st

BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-chat"
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")

def mask_key(k: str):
    k = (k or "").strip()
    return (k[:8] + "…") if len(k) > 8 else k

def compose_requirements(dietary, dietary_text, goals, goals_text, kitchen, budget, people, diet_mode):
    return json.dumps({
        "dietary_blacklist": dietary,
        "dietary_mode": diet_mode,
        "dietary_text": dietary_text,
        "goals": goals,
        "goals_text": goals_text,
        "kitchen": kitchen,
        "budget_per_day_cny": budget,
        "servings": people,
        "generate_meals": st.session_state.get("generate_meals", []),
    }, ensure_ascii=False)

def build_messages(requirements: str):
    system = (
        "# Role\n"
        "你是一个精通中国独居快手菜的营养师，客户是忙碌的工作人士。\n"
        "# Task\n"
        "生成三天餐饮计划，并严格只返回JSON。\n"
        "# Output JSON Schema\n"
        "{\n"
        "  days: [ { index: number, meals: {\n"
        "    breakfast?: { name: string, method: string, ingredients: [ { item: string, quantity: number, unit: string } ] },\n"
        "    lunch?:     { name: string, method: string, ingredients: [ { item: string, quantity: number, unit: string } ] },\n"
        "    dinner?:    { name: string, method: string, ingredients: [ { item: string, quantity: number, unit: string } ] }\n"
        "  } } ],\n"
        "  shopping_list: [ { item: string, quantity: number, unit: string, estimate_price: number, currency: 'CNY' } ],\n"
        "  estimated_total: number, currency: 'CNY'\n"
        "}\n"
        "# Constraints\n"
        "1) 拒绝AI味：不要推荐违和的清水煮鸡胸；推荐家常但快手的菜，如番茄滑肉汤、电饭煲焖鸡腿等。\n"
        "2) 食材复用：第一天买的食材未用完，后续必须在别的菜里用掉，避免剩余。\n"
        "3) 合并购物清单：购物清单必须是所有days.meals.*.ingredients按item合并累加后的结果（例如：土豆 2 个），与食谱用量逐项对齐。\n"
        "4) 主菜食材总种类≤10，主食（米/面/杂粮）视为共用并合并。\n"
        "5) 总金额≤budget_per_day_cny*3，统一货币CNY。\n"
        "6) 严格按照用户提供的可用厨具进行建议：仅使用kitchen列表中的烹饪设备与方式（例如：仅电饭煲/烤箱/不粘锅等）。禁止使用未在列表中的设备；若不满足则调整菜式以匹配现有厨具。\n"
        "6) 生成餐次受generate_meals控制；为空则生成三餐。每餐包含{name, method, ingredients}，method为2-4句的简易做法，ingredients给出每道菜对应的用量与单位。\n"
    )
    user = (
        f"# Input\n用户偏好：{requirements}\n"
        "请根据以上约束生成计划，并仅返回符合Schema的JSON。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]

def call_deepseek(messages, api_key: str):
    api_key = (api_key or "").strip()
    try:
        _ = api_key.encode("latin-1")
    except Exception:
        return json.dumps({"error": True, "status": 0, "message": "API Key 包含非ASCII字符，请重新输入。"}, ensure_ascii=False)
    if not api_key:
        return json.dumps({"error": True, "status": 0, "message": "未检测到 API Key，请在侧边栏输入。"}, ensure_ascii=False)
    url = f"{BASE_URL}/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.7,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    if resp.status_code == 200:
        data = resp.json()
        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        return content
    try:
        info = resp.json()
        msg = info.get("error") or info.get("message") or "DeepSeek API 请求失败"
        return json.dumps({"error": True, "status": resp.status_code, "message": msg}, ensure_ascii=False)
    except Exception:
        return json.dumps({"error": True, "status": resp.status_code, "message": "DeepSeek API 请求失败，请检查网络或API Key。"}, ensure_ascii=False)

def extract_json(text: str):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"```(?:json)?\n([\s\S]*?)```", text)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                pass
    return None

def sum_total_from_list(shopping_list):
    total = 0.0
    for item in shopping_list or []:
        try:
            total += float(item.get("estimate_price", 0) or 0)
        except Exception:
            pass
    return round(total, 2)

def render_meal_plan(plan: dict, meal_filter: list):
    st.header("三天食谱")
    days = plan.get("days", [])
    for i, d in enumerate(days, start=1):
        meals = d.get("meals", {})
        st.subheader(f"第 {i} 天")
        cols = st.columns(3)
        show = ["breakfast", "lunch", "dinner"] if not meal_filter else meal_filter
        mapping = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}
        for idx, key in enumerate(show):
            with cols[idx]:
                st.caption(mapping.get(key, key))
                m = meals.get(key)
                if isinstance(m, dict):
                    st.write(m.get("name", "-"))
                    st.write(m.get("method", "-"))
                    ings = m.get("ingredients") or []
                    if ings:
                        with st.expander("用量"):
                            st.table([{ "食材": ing.get("item","-"), "数量": ing.get("quantity","-"), "单位": ing.get("unit","-") } for ing in ings])
                else:
                    st.write(m or "-")

def ensure_basics_aggregated(shopping_list, currency, budget_per_day):
    condiments = {"食用油", "料酒", "生抽", "酱油", "醋", "香油", "黑胡椒", "食盐", "白砂糖"}
    filtered = [x for x in shopping_list if str(x.get("item")) not in condiments]
    agg_cost = 3.0
    if isinstance(budget_per_day, (int, float)) and budget_per_day > 0:
        agg_cost = round(min(max(budget_per_day * 0.15, 2.0), 6.0), 1)
    filtered.append({
        "item": "调料(食用油、料酒、生抽、酱油、醋、香油、黑胡椒、食盐、白砂糖)",
        "quantity": 1,
        "unit": "份",
        "estimate_price": agg_cost,
        "currency": currency,
    })
    return filtered

def compress_shopping_list(shopping_list, max_kinds=10):
    groups = {}
    for it in shopping_list:
        name = str(it.get("item"))
        g = groups.setdefault(name, {"item": name, "quantity": 0, "unit": it.get("unit"), "estimate_price": 0, "currency": it.get("currency")})
        try:
            g["quantity"] = (g["quantity"] or 0) + float(it.get("quantity", 0) or 0)
        except Exception:
            pass
        try:
            g["estimate_price"] = (g["estimate_price"] or 0) + float(it.get("estimate_price", 0) or 0)
        except Exception:
            pass
    items = list(groups.values())
    if len(items) <= max_kinds:
        return items
    items.sort(key=lambda x: x.get("estimate_price", 0), reverse=True)
    return items[:max_kinds]

def enforce_budget_cap(shopping_list, cap):
    if not isinstance(cap, (int, float)) or cap <= 0:
        return shopping_list
    total = sum(float(x.get("estimate_price", 0) or 0) for x in shopping_list)
    over = total - cap
    if over <= 0:
        return shopping_list
    # Reduce lowest price item to meet cap
    idx = min(range(len(shopping_list)), key=lambda i: float(shopping_list[i].get("estimate_price", 0) or 0))
    target = shopping_list[idx]
    new_price = max(0.0, float(target.get("estimate_price", 0) or 0) - over)
    target["estimate_price"] = round(new_price, 2)
    return shopping_list

def render_shopping_list(plan: dict):
    shopping_list = plan.get("shopping_list", [])
    currency = plan.get("currency") or (shopping_list[0].get("currency") if shopping_list else "CNY")
    budget_per_day = 0
    try:
        budget_per_day = json.loads(st.session_state.get("requirements", "{}")).get("budget_per_day_cny", 0)
    except Exception:
        pass
    shopping_list = ensure_basics_aggregated(shopping_list, currency, budget_per_day)
    shopping_list = compress_shopping_list(shopping_list, max_kinds=10)
    cap = (budget_per_day or 0) * 3
    shopping_list = enforce_budget_cap(shopping_list, cap)
    st.subheader("购物清单与预算")
    st.table([{ "名称": it.get("item","-"), "数量": it.get("quantity","-"), "单位": it.get("unit","-"), "价格": f"{it.get('estimate_price',0)} {currency}" } for it in shopping_list])
    est_total = plan.get("estimated_total")
    if not isinstance(est_total, (int, float)):
        est_total = sum_total_from_list(shopping_list)
    st.write(f"合计：{est_total} {currency}")

st.set_page_config(page_title="智能饮食助手", page_icon="🥑", layout="wide")

# 纯 Python 布局，无自定义样式

diet_mode_options = ["均衡饮食 (不挑食)", "低碳水/减脂", "高蛋白/增肌", "素食主义", "生酮饮食"]
diet_blacklist_options = ["不要香菜", "不要葱姜蒜", "不要辛辣", "不吃海鲜", "不吃内脏", "不吃羊肉", "乳糖不耐受 (不喝牛奶)", "坚果过敏", "无麸质"]
kitchen_options = ["明火/燃气灶", "电磁炉", "电饭煲", "微波炉", "空气炸锅", "烤箱"]
meal_generate_options = ["早餐", "午餐", "晚餐"]

with st.sidebar:
    st.header("输入")
    api_key = st.text_input("请输入 DeepSeek API Key", value="", type="password", help="还没有 Key？去 platform.deepseek.com 申请一个")
    st.session_state["api_key"] = (api_key or "").strip()

st.title("🥑 智能饮食助手")
st.caption("Based on DeepSeek · 为中国胃定制的 AI 营养师")

if not st.session_state.get("api_key"):
    st.warning("👈 请在左侧侧边栏输入您的 DeepSeek API Key 才能继续。")
    st.stop()

with st.sidebar:
    with st.form("sidebar_form"):
        diet_mode = st.selectbox("饮食模式", options=diet_mode_options, index=0)
        dietary = st.multiselect("忌口黑名单", options=diet_blacklist_options, default=[])
        dietary_text = st.text_input("其他忌口", value="")
        kitchen = st.multiselect("可用厨具", options=kitchen_options, default=["电饭煲", "明火/燃气灶"]) 
        st.caption("AI 会根据你的厨具为你推荐做法（例如：只有电饭煲时推荐焖饭）。")
        sel_meals = st.multiselect("生成餐次", options=meal_generate_options, default=["晚餐"])
        map_keys = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner"}
        st.session_state["generate_meals"] = [map_keys[m] for m in sel_meals]
        budget = st.number_input("每日预算(CNY)", min_value=0, step=10, value=0)
        people = st.number_input("人数(份)", min_value=1, step=1, value=1)
        submitted = st.form_submit_button("生成食谱")
        if submitted:
            req_struct = compose_requirements(dietary, dietary_text, [], "", kitchen, budget, people, diet_mode)
            st.session_state["requirements"] = req_struct
            with st.spinner("正在生成……"):
                messages = build_messages(req_struct)
                content = call_deepseek(messages, st.session_state.get("api_key"))
                plan = extract_json(content) if isinstance(content, str) else None
                st.session_state["plan"] = plan

if st.session_state.get("plan"):
    plan = st.session_state["plan"]
    if isinstance(plan, dict) and plan.get("error"):
        st.error(plan.get("message") or "API 调用错误")
    else:
        render_meal_plan(plan, st.session_state.get("generate_meals", []))
        with st.expander("购物清单与预算"):
            render_shopping_list(plan)
else:
    st.info("在左侧设置偏好与计划，然后点击‘生成食谱’，此处将展示三天食谱与购物清单。")

