# Installation

## Requirements

- Python 3.12 or newer
- Ollama (https://ollama.com/download) for model runs
- git (optional, for `git_status` and `git_diff`)

## Ollama setup

1. Install Ollama from https://ollama.com/download.
2. Start it (the desktop app starts the server, or run `ollama serve`).
3. Pull a model:

```bash
ollama pull qwen2.5:3b
```

`qwen2.5:3b` is a smaller model choice; the memory required depends on the
model quantization and Ollama setup. Larger models may provide better tool use
on systems with more memory. The default server address is
`http://127.0.0.1:11434`. If you changed it, set `OLLAMA_HOST` or edit
`ollama_host` in the config.

## Install local-agent

Get the source (git clone or download a ZIP and unpack it), then install in
editable mode.

### Windows PowerShell

```powershell
cd local-agent
py -3.12 -m pip install -e ".[dev]"
```

If `local-agent` is not found after install, the Python Scripts folder is not
on PATH. Use `py -3.12 -m local_agent` instead, or add the folder to PATH:

```powershell
$scripts = py -3.12 -c "import sysconfig; print(sysconfig.get_path('scripts'))"
[Environment]::SetEnvironmentVariable("Path", $env:Path + ";$scripts", "User")
```

Open a new terminal after you change PATH.

### Windows CMD

```bat
cd local-agent
py -3.12 -m pip install -e ".[dev]"
```

If needed, run the script by full path, for example
`%LOCALAPPDATA%\Programs\Python\Python312\Scripts\local-agent.exe version`.

### Linux and macOS

```bash
cd local-agent
python3.12 -m pip install -e ".[dev]"
```

If the command is not found, the scripts folder is not on PATH:

```bash
export PATH="$HOME/.local/bin:$PATH"   # Linux, when pip installs to ~/.local
```

On macOS with python.org Python, the scripts folder is
`/Library/Frameworks/Python.framework/Versions/3.12/bin`.

The package also runs without the console script:

```bash
python -m local_agent --help
```

## Verify the install

From any folder outside the project:

```bash
local-agent version
local-agent --help
```

Then create a config for your project:

```bash
cd your-project
local-agent init
local-agent doctor
```

`doctor` checks Python, config, Ollama, the model, the data folder, git and
test detection. It exits with code 1 on a failure.

## Where files go

- Config: `~/.config/local-agent/config.toml`
- Data (SQLite store): platform data folder:
  - Windows: `%LOCALAPPDATA%\local-agent`
  - Linux: `~/.local/share/local-agent`
  - macOS: `~/Library/Application Support/local-agent`

Set `LOCAL_AGENT_CONFIG` or `LOCAL_AGENT_DATA_DIR` to change these paths.
