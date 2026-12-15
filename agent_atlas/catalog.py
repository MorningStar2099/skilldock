"""Local inventory. Runtime launchers, skill locations and conversation stores are independent."""
import os
import json
import shutil
from pathlib import Path

# id, brand, desktop launcher, CLI aliases, local evidence, skill locations
PRODUCTS = [
 ('codex','Codex','AppData/Local/Packages/OpenAI.Codex_*/LocalCache|AppData/Roaming/Codex','codex','.codex','.codex/plugins/cache/*/*/*/skills'),
 ('claude','Claude','AppData/Local/AnthropicClaude/claude.exe|AppData/Local/Programs/Claude/Claude.exe','claude','.claude','.claude/plugins/cache/*/*/*/skills'),
 ('dsh','DeepSeek Harness','AppData/Local/Programs/deepseek harness/DeepSeek Harness.exe','dsh deepseek-harness','.dsh','.dsh/profiles/*/plugins/*/skills'),
 ('workbuddy','WorkBuddy','AppData/Local/Programs/WorkBuddy/WorkBuddy.exe','workbuddy','.workbuddy','AppData/Local/Programs/WorkBuddy/versions/*/resources/app.asar.unpacked/resources/plugins/workbuddy-builtin/skills|AppData/Local/Programs/WorkBuddy/versions/*/resources/app.asar.unpacked/cli/builtin/skills'),
 ('workbuddy-ai','WorkBuddy AI','AppData/Local/Programs/WorkBuddyAI/WorkBuddyAI.exe','','.workbuddy-ai','.workbuddy-ai/skills|AppData/Local/Programs/WorkBuddyAI/resources/app.asar.unpacked/resources/plugins/workbuddy-builtin/skills'),
 ('kimi','Kimi Code','AppData/Local/Programs/Kimi Code/Kimi Code.exe','kimi kimi-code','.kimi-code','.kimi-code/skills|.kimi/skills|.kimi-code/plugins/managed/*/skills'),
 ('kimi-work','Kimi','AppData/Local/Programs/kimi/Kimi.exe','','.kimi-work','AppData/Local/Programs/kimi/resources/resources/builtin-skills|AppData/Local/Programs/kimi/resources/resources/skills'),
 ('antigravity','Antigravity','AppData/Local/Programs/antigravity/Antigravity.exe','','.gemini/antigravity','.gemini/antigravity/builtin/skills|.gemini/antigravity/builtin/contrib/skills|.gemini/antigravity/skills'),
 ('agy','Antigravity CLI','','agy','.gemini/antigravity-cli','.gemini/antigravity-cli/builtin/skills|.gemini/antigravity-cli/builtin/contrib/skills|.gemini/antigravity-cli/skills'),
 ('gemini','Gemini CLI','','gemini','.gemini/config','.gemini/config/plugins/*/skills'),
 ('minimax','MiniMax Code','AppData/Local/Programs/minimaxcode/MiniMax Code/MiniMax Code.exe','mcode','.minimax','.minimax/skills|.minimax/.builtin-skills|.minimax/v2/plugin-cache/official/*/skills|.mavis/skills|.mavis/.builtin-skills|.mavis/v2/plugin-cache/official/*/skills'),
 ('opencode','OpenCode','AppData/Local/Programs/OpenCode/OpenCode.exe','opencode','.local/share/opencode','.config/opencode/skills|.opencode/skills'),
 ('codebuddy','CodeBuddy','AppData/Local/Programs/CodeBuddy/CodeBuddy.exe','codebuddy cbc','.codebuddy','.codebuddy/skills|.codebuddy/plugins/cache/*/*/*/skills'),
 ('hermes','Hermes Agent','','hermes','AppData/Local/hermes','AppData/Local/hermes/skills|.hermes/skills'),
 ('orca','Orca','AppData/Local/Programs/orca/Orca.exe','orca','.orca','.orca/bots/*/skills|.orca/bots/*/.agents/skills|AppData/Local/Programs/orca/resources/skill-data|AppData/Local/Programs/orca/resources/skills|AppData/Local/Programs/orca/resources/native-chat-visuals/skills'),
 ('doubao','豆包','AppData/Local/Programs/Doubao/Doubao.exe|AppData/Local/Doubao/Application/Doubao.exe','doubao','AppData/Roaming/Doubao','.doubao/skills|AppData/Local/Doubao/User Data/*/.doubao/skills'),
 ('doubao-work','豆包工作','AppData/Local/DoubaoWork/Application/DoubaoWork.exe','','AppData/Roaming/DoubaoWork','DoubaoWork/skills|AppData/Local/DoubaoWork/User Data/*/.doubao/skills'),
 ('qoder','Qoder','AppData/Local/Programs/qoder/Qoder.exe','qodercli qoder','.qoder','.qoder/skills|.qoderwork/skills|.qoder/plugins/cache/*/*/*/skills|AppData/Local/Programs/qoder/resources/collaboration'),
 ('qwen','千问','AppData/Local/Qianwen/Application/Qianwen.exe','','AppData/Local/Qianwen','AppData/Local/Qianwen/User Data/qwen-agent/*/skills'),
 ('qwenwork','千问工作','AppData/Local/Programs/QwenWorkCN/QwenWorkCN.exe','','.qwenworkcn','.qwenworkcn/skills|.qwenworkcn/bin/computer-use/skills'),
 ('qwen-cli','Qwen Code','','qwen','.qwen','.qwen/skills'),
 ('trae','TRAE','AppData/Local/Programs/Trae/Trae.exe','trae','.trae','.trae/skills|.trae/builtin/baseline/*/skills|.trae/builtin/baseline/*/*/skills|.trae/builtin_skills'),
 ('trae-cn','TRAE 中国版','AppData/Local/Programs/Trae CN/Trae CN.exe','trae-cn','.trae-cn','.trae-cn/skills|.trae-cn/builtin/baseline/*/skills|.trae-cn/builtin/baseline/*/*/skills|.trae-cn/builtin/scopes/*/*/*/skills|.trae-cn/builtin/scopes/*/*/*/*/skills|.trae-cn/plugins/trae-remote-official/*/*/skills'),
 ('marvis','Marvis','AppData/Local/Programs/marvies/Marvis/Application/MarvisLauncher.exe','','.marvis','.marvis/skills|AppData/Local/Programs/marvies/Marvis/MarvisAgent/*/skills'),
 ('ego','ego','AppData/Local/Programs/ego lite/Application/ego.exe|C:/Program Files/Citro Labs/ego lite/Application/ego.exe','ego-browser','.ego','AppData/Local/Programs/ego lite/Application/*/ego-skills'),
 ('openfilm','OpenFilm','AppData/Local/Programs/openfilm/OpenFilm.exe','','.openfilm','.openfilm/skills|.openfilm/skill-catalog/*'),
 ('coze','扣子 Coze','AppData/Local/Programs/Coze/Coze.exe','coze','.coze','.coze/skills'),
 ('devin','Devin','AppData/Local/Programs/Devin/Devin.exe','devin','AppData/Roaming/Devin','AppData/Roaming/Devin/cli/plugins/discovered/*/*/skills|.devin/skills'),
 ('factory','Factory Droid','','droid','.factory','.factory/skills'),
 ('command','Command Code','','commandcode command-code','.commandcode','.commandcode/skills'),
 ('crush','Crush','','crush','.config/crush','.config/crush/skills'),
 ('chatgpt','ChatGPT','AppData/Local/Packages/OpenAI.ChatGPT*|AppData/Roaming/ChatGPT','','',''),
 ('openclaw','OpenClaw','','openclaw','.openclaw','.openclaw/skills|.openclaw/workspace/skills'),
 ('ollama','Ollama','AppData/Local/Programs/Ollama/ollama app.exe','ollama','.ollama',''),
 ('cursor','Cursor','AppData/Local/Programs/cursor/Cursor.exe','cursor-agent agent','.cursor','.cursor/skills|.cursor/skills-cursor|.cursor/plugins/cache/*/*/*/skills'),
 ('windsurf','Windsurf','AppData/Local/Programs/Windsurf/Windsurf.exe','windsurf','.codeium/windsurf','.codeium/windsurf/skills'),
 ('copilot','GitHub Copilot','','copilot','.copilot','.copilot/skills|.github/skills'),
 ('stravia','Stravia','AppData/Local/Programs/Stravia/stravia-desktop.exe','','AppData/Roaming/cn.stravia.agent-infra',''),
 ('tapnow','TapNow','AppData/Local/Programs/tapnow/TapNow.exe','','AppData/Roaming/TapNow',''),
 ('maibot','MaiBot','AppData/Local/Programs/maibot/MaiBot OneKey/MaiBot OneKey.exe','','AppData/Roaming/MaiBotOneKeyDesktop',''),
 ('folia','Folia','AppData/Local/Programs/Folia/Folia.exe','','AppData/Roaming/Folia',''),
 ('t3','T3 Code','AppData/Local/Programs/T3 Code/T3 Code.exe','','.t3',''),
 ('agent-browser','Agent Browser','','agent-browser','.agent-browser',''),
 ('arkcli','Ark CLI','','arkcli','.arkcli',''),
 ('cagent','Docker Agent','','cagent','.config/cagent',''),
 ('aider','Aider','','aider','.aider',''),
 ('goose','Goose','AppData/Local/Programs/Goose/Goose.exe','goose','.config/goose','.config/goose/skills'),
 ('shared','共享技能','','','.agents/skills','.agents/skills'),
 ('local','本地技能包','','','',''),
]
NAMES={p[0]:p[1] for p in PRODUCTS}
LOGOS={'dsh':'dsh','kimi':'kimi-code','minimax':'mmcode','agy':'antigravity','kimi-work':'kimi','trae-cn':'trae','qwenwork':'qwen','qwen-cli':'qwen','chatgpt':'openai'}
def extend(agents):
    known={a['id'] for a in agents}
    for key,name,*_ in PRODUCTS:
        if key not in known:
            agents.insert(-1,dict(id=key,label=name,color='#637d98',origin=key,roots=[]))

def expand(home, patterns):
    for pattern in filter(None,patterns.split('|')):
        p=Path(pattern)
        if p.is_absolute():
            if home!=Path.home():continue
            base=Path(p.anchor)
            pattern=str(p.relative_to(base))
        else:base=home
        try:
            yield from (base.glob(pattern) if '*' in pattern else [base/pattern])
        except OSError:continue

def registered_apps():
    try:import winreg
    except ImportError:return {}
    apps={}
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for branch in (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'):
            try:
                with winreg.OpenKey(hive,branch) as key:
                    for j in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            with winreg.OpenKey(key,winreg.EnumKey(key,j)) as item:
                                name=winreg.QueryValueEx(item,'DisplayName')[0].lower()
                                icon=winreg.QueryValueEx(item,'DisplayIcon')[0].split(',')[0].strip('"')
                                if icon and os.path.isfile(icon):apps[name]=icon
                        except OSError:continue
            except OSError:continue
    return apps

def inventory(home):
    real=home==Path.home()
    apps=registered_apps() if real else {}
    programs=[]; extra={}
    paths=[str(home/x) for x in ['AppData/Roaming/npm','.local/bin','.bun/bin','.kimi-code/bin','AppData/Local/Programs/OpenAI/Codex/bin','AppData/Local/hermes/bin','AppData/Local/agy/bin','.factory/bin','AppData/Local/Microsoft/WinGet/Links']]
    if real: paths.extend(os.environ.get('PATH','').split(os.pathsep))
    paths=list(dict.fromkeys(x for x in paths if x and not x.startswith('\\\\') and Path(x).is_absolute() and os.path.isdir(x)))
    for key,name,desk,cli,data,patterns in PRODUCTS:
        roots=extra[key]=[p for p in expand(home,patterns) if os.path.isdir(p)]
        if key in ('workbuddy','workbuddy-ai'):
            for root in roots[:]:
                if root.parent.name=='workbuddy-builtin':
                    roots.extend((root.parent/'builtin-plugins').glob('*/skills'))
                    roots.append(root.parent/'builtin-plugins')
            cache=home/('.'+key)/'plugins'
            try:
                entries=json.loads((cache/'installed_plugins.json').read_text('utf8'))['plugins']
                for rows in entries.values():
                    for row in rows:
                        p=Path(row['installPath'])
                        if p.is_relative_to(cache/'cache') and '..' not in p.parts and p.is_dir():
                            roots.append(p/'skills' if (p/'skills').is_dir() else p)
            except (OSError,ValueError,TypeError,KeyError,AttributeError):pass
        if key=='codex' and real and os.getenv('CODEX_HOME'):
            root=Path(os.environ['CODEX_HOME'])
            if root.is_absolute() and root!=home/'.codex':
                roots.append(root/'skills');roots.extend(root.glob('plugins/cache/*/*/*/skills'))
        if key in ('shared','local'):continue
        info=dict(id=key,name=name,logo=LOGOS.get(key,key))
        exe=next((p for p in expand(home,desk) if os.path.exists(p)),None)
        found=next((v for k,v in apps.items() if k==name.lower() or k.startswith(name.lower()+' 0.') or k.startswith(name.lower()+' 1.')),None) if desk else None
        if exe or found:
            desktop=dict(info)
            if key=='codex' and exe and 'Packages' in exe.parts:
                desktop['name']='Codex · ChatGPT'
            programs.append(dict(**desktop,kind='desktop',path=str(found or exe),verified=bool(found or os.path.isfile(exe) or 'Packages' in exe.parts)))
        command=next((p for cmd in cli.split() for p in [shutil.which(cmd,path=os.pathsep.join(paths)) if paths else None] if p),None)
        if command:
            programs.append(dict(**info,kind='cli',path=str(command),verified=True))
        if not (exe or found or command) and ((data and (home/data).is_dir()) or roots):
            programs.append(dict(**info,kind='desktop' if desk else 'cli',path=str(home/data if data else roots[0]),verified=False))
    known={Path(p[4]).parts[0] for p in PRODUCTS if p[4]}
    for p in home.glob('.*/skills'):
        if p.parent.name not in known and p.parent.name not in ('.mavis','.qoderwork','.config','.local','.gemini','.git','.ssh','.cache') and p.is_dir() and any(p.glob('*/SKILL.md')):
            extra['local'].append(p)
            programs.append(dict(id='local',name=p.parent.name.lstrip('.'),kind='unknown',path=str(p),verified=False,logo=''))
    return programs,extra
