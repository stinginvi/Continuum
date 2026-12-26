from ..contracts import Agent, Registry

MANUAL = frozenset({"manual"})
DESKTOP = Agent("codex", "Codex", MANUAL | {"first_prompt","capture","lifecycle"})
BUILTINS = Registry(DESKTOP, Agent("chatgpt","ChatGPT",MANUAL),
                    Agent("claude","Claude",MANUAL),Agent("other","其他",MANUAL),
                    Agent("notes","个人笔记",MANUAL))
PLATFORMS = tuple(x.title for x in BUILTINS.supporting("manual"))
