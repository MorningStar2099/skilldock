import re
from pathlib import Path
from .catalog import NAMES

def provenance(path,agent,kind):
    app=NAMES.get(agent,'自定义目录')
    p=Path(path).as_posix().lower()
    if '/.system/' in p or '/builtin' in p or '/.builtin-skills/' in p or '/resources/' in p or '/marvisagent/' in p or '/openai-bundled/' in p or '/openai-primary-runtime/' in p or '/workbuddy-builtin/' in p:
        return 'builtin',app+' 自带',True
    if '/plugins/' in p or '/plugin-cache/' in p:
        return 'plugin',app+' 插件提供',True
    if '/skill-catalog/' in p:return 'plugin',app+' 本地技能目录',True
    if kind=='symlink' or agent=='shared' or 'ego-skills/' in p:
        target=Path(path).resolve().as_posix().lower()
        if 'ego-skills/' in target:return 'shared','ego 浏览器提供的共享技能',True
        return 'shared',('放在共享目录，多个工具可用' if agent=='shared' else app+' 通过链接共用'),True
    if kind=='copy':return 'copy','用 SkillDock 复制到 '+app,False
    if agent=='local':return 'local','本地技能包，未确认安装',True
    if agent=='custom':return 'local','来自你添加的目录',False
    if agent=='hermes' and (Path(path).parents[2]/'hermes-agent/skills'/Path(path).parent.name/Path(path).name/'SKILL.md').exists():
        return 'builtin','Hermes Agent 自带',True
    return 'user',app+' 用户目录，安装者未知',agent not in ('codex','claude','dsh','gemini','workbuddy')

from .glossary import TERMS
GROUPS=[
 ('影音创作',r'video|music|film|song|seedance|director|audio|frame|motion|beat-cut|剧|剪辑'),
 ('图像与设计',r'image|design|visual|poster|photo|ardot|theme|ui-|绘图'),
 ('浏览与检索',r'browser|search|research|retrieval|chrome|搜索'),
 ('开发与测试',r'api-|code-review|github|web-app|test|debug|development|deploy|python|coding|开发'),
 ('助手与自动化',r'agent|plugin|skill|creator|assistant|workflow|automation|pet|mcp|schedule'),
 ('文档与办公',r'office|doc|excel|xlsx|sheet|pdf|ppt|slides|report|write|mail|文档|表格'),
]
def explain(name,desc,text):
    key=re.split(r'_[\u4e00-\u9fff]| v\d',name.lower())[0]
    title,category=TERMS.get(key,('','其他'))
    for cat,rx in GROUPS:
        if re.search(rx,key):
            category=cat
            break
    if title:return title+'。',category
    for raw in [desc,*text.splitlines()[:20]]:
        clean=re.sub(r'^(?:#+|\*+|description:|用途[:：]|简介[:：])\s*','',raw.strip()).strip('"')
        if len(re.findall('[一-龥]',clean))>=5:
            phrase=re.split('[。！？；]|[，、](?=适用|用于|支持|包括)',clean)[0]
            if len(phrase)>42:phrase=phrase[:40].rsplit('，',1)[0]+'…'
            return phrase.rstrip('，。')+'。',category
    for rx,phrase in [(r'translat','在不同语言之间翻译内容'),(r'summariz','提炼文本要点并生成摘要'),(r'screenshot','截取并保存屏幕画面'),(r'weather','查询天气预报'),(r'convert','转换文件或数据格式'),(r'rename','按规则重命名文件'),(r'calendar','查看与安排日程'),(r'backup','备份文件或数据'),(r'database','查询和管理数据库'),(r'email','编写和处理邮件'),(r'pdf','读取和处理 PDF 文件'),(r'video','制作或分析视频'),(r'image','生成或编辑图片'),(r'browser','操作浏览器并读取网页'),(r'search','检索和整理资料'),(r'code','处理代码与开发任务')]:
        if re.search(rx, key+' '+desc.lower()):return phrase+'。',category
    return '暂时无法判断用途，请查看原文。',category
