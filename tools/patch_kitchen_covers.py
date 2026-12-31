# -*- coding: utf-8 -*-
"""给厨房页加菜谱效果图：卡片封面懒加载 + 详情/成品用 cover。"""
from pathlib import Path

PAGE = Path(r"D:\.astrbot_launcher\instances\faf6cca4-d694-40ed-a27e-af60d6b72064\core\data\plugins\astrbot_plugin_maid_cooking\pages\console\index.html")
html = PAGE.read_text(encoding="utf-8")
orig_len = len(html)

# 1) 追加封面样式
if "/* mk-cover */" not in html:
    idx = html.rfind("</style>")
    assert idx > 0, "找不到 </style>"
    html = html[:idx] + "\n/* mk-cover */\n.cover{overflow:hidden;position:relative}\n.cover img{width:100%;height:100%;object-fit:cover;display:block}\n.cover .emo{position:relative;z-index:1}\n" + html[idx:]

# 2) 卡片加 data-cover，并在渲染后懒加载封面
old_card = """return '<div class="card2" data-id="'+esc(r.id)+'" tabindex="0" role="button"><div class="cover">'+esc(r.emoji)+'</div><div class="body">"""
new_card = """return '<div class="card2" data-id="'+esc(r.id)+'" tabindex="0" role="button"><div class="cover" data-cover="'+esc(r.id)+'"><span class="emo">'+esc(r.emoji)+'</span></div><div class="body">"""
assert old_card in html, "卡片模板没匹配上"
html = html.replace(old_card, new_card, 1)

anchor = """  $("grid").querySelectorAll(".card2").forEach(function(el){"""
hydrate = """  hydrateCovers(list);
  $("grid").querySelectorAll(".card2").forEach(function(el){"""
assert anchor in html, "grid 渲染锚点没匹配上"
html = html.replace(anchor, hydrate, 1)

# 3) 封面缓存与懒加载
helpers = """
/* ---------- 菜谱效果图（懒加载，卡片封面） ---------- */
var COVERS={};
function coverOf(id){return COVERS[id]||"";}
async function hydrateCovers(items){
  var need=(items||[]).filter(function(r){return r&&r.has_cover&&!COVERS[r.id];}).map(function(r){return r.id;});
  if(!need.length)return;
  for(var i=0;i<need.length;i+=20){
    var chunk=need.slice(i,i+20);
    try{
      var d=await apiGet("page/covers?ids="+encodeURIComponent(chunk.join(",")));
      var got=d.items||{};
      Object.keys(got).forEach(function(k){COVERS[k]=got[k];});
    }catch(e){/* 取不到就保留 emoji */}
  }
  document.querySelectorAll(".cover[data-cover]").forEach(function(el){
    var url=COVERS[el.dataset.cover];
    if(url&&!el.querySelector("img")){el.innerHTML='<img alt="" src="'+url+'">';}
  });
}
function renderGrid(list){
"""
old_grid = "\nfunction renderGrid(list){\n"
assert old_grid in html, "renderGrid 定义没匹配上"
html = html.replace(old_grid, "\n" + helpers, 1)

# 4) 成品图标题按来源区分
html = html.replace("""+(rec.image_url?'<div class="sec"><h3>随手拍</h3>""",
                    """+(rec.image_url?'<div class="sec"><h3>'+(rec.image_source==="cover"?"这道菜的样子":"随手拍")+'</h3>""", 1)
html = html.replace("""这次没拍成：'+esc(res.photo_error||"ComfyUI 没响应")""",
                    """这次没配上图：'+esc(res.photo_error||"没有效果图")""", 1)

PAGE.write_text(html, encoding="utf-8")
print("page bytes:", orig_len, "->", len(html))
