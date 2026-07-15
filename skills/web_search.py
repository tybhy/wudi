"""联网搜索 Skill —— 必应中国聚合搜索，零配置零 Key"""
skill_info = {"name": "联网搜索", "description": "搜索必应获取最新信息，零配置，无需 API Key", "icon": "🔍", "version": "1.0.0"}

def run(query, count=5):
    """搜索必应中国，返回前 count 条结果摘要"""
    try:
        import requests
        from bs4 import BeautifulSoup
    except ImportError:
        return "错误：缺少依赖库 requests 或 beautifulsoup4，请运行 pip install requests beautifulsoup4"

    url = "https://cn.bing.com/search"
    params = {"q": query, "count": count, "mkt": "zh-CN"}
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        results = []
        for item in soup.select("li.b_algo"):
            title_elem = item.select_one("h2 a")
            desc_elem = item.select_one(".b_caption p")
            if title_elem:
                title = title_elem.get_text(strip=True)
                desc = desc_elem.get_text(strip=True) if desc_elem else ""
                results.append(f"- {title}\n  {desc}")

        if not results:
            return f"未找到与'{query}'相关的结果"

        return "\n\n".join(results[:count])
    except Exception as e:
        return f"搜索失败：{str(e)[:100]}"
