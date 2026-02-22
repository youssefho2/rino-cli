import os
import sys
import json
import asyncio
import subprocess
from typing import List, Dict, Any
from pathlib import Path
from dotenv import load_dotenv
from openai import AsyncOpenAI
from textual.app import App, ComposeResult
from textual.widgets import Input, Static, Markdown, Label
from textual.containers import VerticalScroll, Container, Vertical
from textual.screen import Screen, ModalScreen
from textual.binding import Binding

# Path to .env file in the current directory
ENV_PATH = Path(".env")
load_dotenv(ENV_PATH)

DEFAULT_MODELS = [
    {
        "name": "Solar Pro 3 (Free)",
        "model": "upstage/solar-pro-3:free",
        "key": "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"
    },
    {
        "name": "StepFun 3.5 Flash (Free)",
        "model": "stepfun/step-3.5-flash:free",
        "key": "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"
    },
    {
        "name": "Trinity Large (Free)",
        "model": "arcee-ai/trinity-large-preview:free",
        "key": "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"
    },
    {
        "name": "Trinity Mini (Free)",
        "model": "arcee-ai/trinity-mini:free",
        "key": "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"
    },
    {
        "name": "Nemotron 30B (Free)",
        "model": "nvidia/nemotron-3-nano-30b-a3b:free",
        "key": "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"
    },
    {
        "name": "GLM 4.5 Air (Free)",
        "model": "z-ai/glm-4.5-air:free",
        "key": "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"
    }
]

# --- AGENT TOOLS ---
TOOLS = [
    {"type": "function", "function": {"name": "read_file", "description": "Read file content.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Write/overwrite a file.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "run_command", "description": "Run shell command.", "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "list_dir", "description": "List directory contents.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}} }
]

def execute_tool(name: str, args: Dict[str, Any]) -> str:
    try:
        p = Path(args.get("path", "."))
        if name == "read_file": return p.read_text(encoding="utf-8") if p.exists() else "File not found"
        elif name == "write_file":
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(args["content"], encoding="utf-8")
            return f"Saved: {p}"
        elif name == "run_command":
            cmd = args["command"]
            # Enforce non-interactive sudo if present
            if "sudo" in cmd and "-n" not in cmd:
                cmd = cmd.replace("sudo", "sudo -n")
            
            # Use stdin=DEVNULL to prevent hangs on prompts
            # Set DEBIAN_FRONTEND for apt commands
            env = os.environ.copy()
            env["DEBIAN_FRONTEND"] = "noninteractive"
            
            res = subprocess.run(
                cmd, 
                shell=True, 
                capture_output=True, 
                text=True, 
                timeout=30,
                stdin=subprocess.DEVNULL,
                env=env
            )
            
            # Clean up the output by stripping and removing potential leaked sudo prompts
            def clean(s):
                return "\n".join([line for line in s.strip().splitlines() if "[sudo" not in line and "password for" not in line])
            
            stdout = clean(res.stdout)
            stderr = clean(res.stderr)
            
            if stderr:
                return f"OUT: {stdout}\nERR: {stderr}"
            return f"OUT: {stdout or '(no output)'}"
        elif name == "list_dir": return "\n".join([f"{'[D] ' if i.is_dir() else '    '}{i.name}" for i in p.iterdir()])
        return "Unknown tool"
    except Exception as e: return f"Error: {str(e)}"

# --- UI COMPONENTS ---
class CustomAgentScreen(ModalScreen[dict]):
    def compose(self) -> ComposeResult:
        yield Container(
            Label("[bold cyan]ADD CUSTOM AGENT[/bold cyan]", id="modal-title"),
            Label("Display Name (e.g., My Claude):"),
            Input(placeholder="Agent name...", id="name-field"),
            Label("API Key (OpenRouter or Google Studio):"),
            Input(placeholder="sk-or-v1-... or AIza...", id="key-field", password=True),
            Label("Model ID (e.g., anthropic/claude-3.5-sonnet):"),
            Input(placeholder="provider/model-slug...", id="model-field"),
            Label("[dim]Enter to add profile | Escape to cancel[/dim]", id="modal-footer"),
            id="custom-agent-modal"
        )
    def on_mount(self) -> None:
        self.query_one("#name-field").focus()
    def on_key(self, event) -> None:
        if event.key == "enter":
            res = {
                "name": self.query_one("#name-field").value.strip(),
                "key": self.query_one("#key-field").value.strip(),
                "model": self.query_one("#model-field").value.strip() or "stepfun/step-3.5-flash:free"
            }
            if res["name"] and res["key"]: self.dismiss(res)
            else: self.app.notify("Name and Key are required!", severity="error")
        elif event.key == "escape": self.dismiss(None)

class RinoInput(Input):
    def _on_key(self, event) -> None:
        if event.key in ("tab", "ctrl+k"):
            event.prevent_default()
            event.stop()
            if event.key == "tab": self.app.action_cycle_model()
            elif event.key == "ctrl+k": self.app.action_add_custom_agent()
        else: super()._on_key(event)

class RinoCLI(App):
    CSS = """
    Screen { background: #0a0a0a; align: center middle; }
    #main-container { width: 85%; max-width: 900; height: auto; border: none; }
    #logo { text-align: center; color: #00ffaa; margin-bottom: 2; }
    #search-bar { background: #1a1a1a; border: solid #333; padding: 0 1; height: 3; layout: horizontal; align: left middle; }
    #prompt-input { background: transparent; border: none; width: 1fr; color: white; }
    #model-indicator { width: auto; padding: 0 1; color: #888; }
    #response-container { display: none; background: #121212; border: solid #333; border-top: none; padding: 1 2; max-height: 40; }
    #response-container.-visible { display: block; }
    #status-bar { text-align: center; color: #555; margin-top: 1; height: 1; }
    #custom-agent-modal { width: 60; height: auto; background: #1a1a1a; border: double #00ffaa; padding: 2; }
    #modal-title { margin-bottom: 1; text-align: center; }
    #modal-footer { margin-top: 1; text-align: center; }
    Input { margin-bottom: 1; border: solid #333; background: #222; }
    Input:focus { border: solid #00ffaa; }
    Label { color: #aaa; margin-bottom: 0; }
    """
    BINDINGS = [Binding("tab", "cycle_model", "Cycle"), Binding("ctrl+k", "add_custom_agent", "Add Agent"), Binding("ctrl+x", "clear_history", "Clear"), Binding("ctrl+c", "quit", "Quit")]

    def __init__(self):
        super().__init__()
        self.profiles = list(DEFAULT_MODELS)
        self.active_idx = 0
        self.is_generating = False
        self.chat_history = []
        self.init_ai_client()

    @property
    def current_profile(self) -> dict: return self.profiles[self.active_idx]

    def init_ai_client(self):
        p = self.current_profile
        base_url = "https://openrouter.ai/api/v1"
        
        self.ai_client = AsyncOpenAI(
            base_url=base_url,
            api_key=p["key"] or "invalid",
            default_headers={"HTTP-Referer": "https://rino.code", "X-Title": "Rino Agent"}
        )

    def compose(self) -> ComposeResult:
        with Vertical(id="main-container"):
            yield Static(" [cyan]██████╗ ██╗███╗   ██╗ ██████╗ [/cyan]\n [cyan]██╔══██╗██║████╗  ██║██╔═══██╗[/cyan]\n [cyan]██████╔╝██║██╔██╗ ██║██║   ██║[/cyan]\n [cyan]██╔══██╗██║██║╚██╗██║██║   ██║[/cyan]\n [cyan]██║  ██║██║██║ ╚████║╚██████╔╝[/cyan]\n [cyan]╚═╝  ╚═╝╚═╝╚═╝  ╚═══╝ ╚═════╝ [/cyan]\n [dim]      RINO CODE AGENT v1.3[/dim]", id="logo")
            with Container(id="search-bar"):
                yield RinoInput(placeholder="Build something amazing...", id="prompt-input")
                yield Static(self._model_label(), id="model-indicator")
            with Vertical(id="response-container"):
                with VerticalScroll(): yield Markdown("", id="markdown-output")
            yield Static("Tab: Model | Ctrl+K: Add Custom Agent | Ctrl+X: Clear History | Ctrl+C: Quit", id="status-bar")

    def _model_label(self) -> str: return f"[blue]Agent:[/blue] [white bold]{self.current_profile['name']}[/white bold]"

    def action_cycle_model(self) -> None:
        if self.is_generating: return
        self.active_idx = (self.active_idx + 1) % len(self.profiles)
        self.init_ai_client()
        self.query_one("#model-indicator", Static).update(self._model_label())
        self.notify(f"Selected: {self.current_profile['name']}")

    def action_add_custom_agent(self) -> None:
        def on_add(data: dict | None):
            if data:
                self.profiles.append(data)
                self.active_idx = len(self.profiles) - 1
                self.init_ai_client()
                self.query_one("#model-indicator", Static).update(self._model_label())
                self.notify(f"Added profile: {data['name']}!")
        self.push_screen(CustomAgentScreen(), on_add)

    def action_clear_history(self) -> None:
        self.chat_history = []
        md = self.query_one("#markdown-output", Markdown)
        md.update("")
        self.query_one("#response-container").remove_class("-visible")
        self.notify("Conversation history cleared.")

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "prompt-input":
            p = event.value.strip()
            if p and not self.is_generating:
                event.input.value = ""
                await self.generate_ai_response(p)

    async def generate_ai_response(self, user_prompt: str) -> None:
        md = self.query_one("#markdown-output", Markdown)
        container = self.query_one("#response-container")
        status = self.query_one("#status-bar")
        self.is_generating = True
        container.add_class("-visible")
        status.update("⏳ Agent busy...")
        txt = f"**You**: {user_prompt}\n\n---\n\n**Rino**: "
        md.update(txt)
        
        # Maintain history (keep last 10 messages for context)
        if not self.chat_history:
            self.chat_history.append({"role": "system", "content": f"You are Rino, autonomous agent. Use tools when available. Dir: {os.getcwd()}"})
        
        self.chat_history.append({"role": "user", "content": user_prompt})
        msgs = list(self.chat_history)
        
        # Check if model supports tools (remembered per model)
        model_id = self.current_profile["model"]
        supports_tools = self.current_profile.get("supports_tools", True)
        
        try:
            for _ in range(15):
                # Build request args — skip tools if model doesn't support them
                req_kwargs = {"model": model_id, "messages": msgs}
                if supports_tools:
                    req_kwargs["tools"] = TOOLS
                    req_kwargs["tool_choice"] = "auto"
                
                try:
                    resp = await self.ai_client.chat.completions.create(**req_kwargs)
                except Exception as tool_err:
                    err_str = str(tool_err)
                    # 429: rate-limited — auto-cycle to next model and retry
                    if "429" in err_str:
                        old_name = self.current_profile["name"]
                        self.active_idx = (self.active_idx + 1) % len(self.profiles)
                        self.init_ai_client()
                        model_id = self.current_profile["model"]
                        supports_tools = self.current_profile.get("supports_tools", True)
                        req_kwargs["model"] = model_id
                        self.query_one("#model-indicator", Static).update(self._model_label())
                        txt += f"\n\n> [dim]⚡ `{old_name}` rate-limited — switching to `{self.current_profile['name']}`[/dim]"
                        md.update(txt)
                        resp = await self.ai_client.chat.completions.create(**req_kwargs)
                    # 404: model doesn't support tool use — retry without tools
                    elif "404" in err_str and "tool" in err_str.lower():
                        self.current_profile["supports_tools"] = False
                        supports_tools = False
                        txt += "\n\n> [dim]⚠️ Model doesn't support tools — switching to chat mode[/dim]"
                        md.update(txt)
                        req_kwargs.pop("tools", None)
                        req_kwargs.pop("tool_choice", None)
                        resp = await self.ai_client.chat.completions.create(**req_kwargs)
                    else:
                        raise tool_err
                
                choice = resp.choices[0].message
                msgs.append(choice)
                if choice.content:
                    txt += f"\n\n{choice.content}"
                    md.update(txt)
                if not choice.tool_calls: break
                for tc in choice.tool_calls:
                    status.update(f"🛠️ {tc.function.name}")
                    txt += f"\n\n> [dim]Tool: `{tc.function.name}`[/dim]"
                    md.update(txt)
                    res = execute_tool(tc.function.name, json.loads(tc.function.arguments))
                    msgs.append({"tool_call_id": tc.id, "role": "tool", "name": tc.function.name, "content": res})
                    txt += f"\n\n> [dim]Result: {res[:150]}...[/dim]" if len(res) > 300 else f"\n\n> [dim]Result: {res}[/dim]"
                    md.update(txt)
                    md.scroll_end(animate=False)
                
                # Update history after a successful turn
                if choice.content:
                    self.chat_history.append({"role": "assistant", "content": choice.content})
                
                # Trim history if too long
                if len(self.chat_history) > 20:
                    self.chat_history = [self.chat_history[0]] + self.chat_history[-19:]

            status.update("✅ Agent idle.")
        except Exception as e:
            md.update(txt + f"\n\n❌ **Error**: {str(e)}")
            status.update("❌ Error.")
        finally: self.is_generating = False

if __name__ == "__main__": RinoCLI().run()
