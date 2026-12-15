-- Claude Code の session を一覧する neo-tree 風サイドバー
--
-- 描画とキー操作は claude_sidebar.py（左端の pane で動く）が担当する。
-- session を開く・新規作成するといった WezTerm 側の操作は、スクリプトが
-- OSC 1337 SetUserVar（claude_sidebar_action）で送ってきた依頼をここで実行する。
local wezterm = require("wezterm")
local act = wezterm.action
local workspace = require("workspace")

local M = {}

local SCRIPT = wezterm.config_dir .. "/claude_sidebar.py"
local WIDTH = 34 -- サイドバーの幅（セル数）

local function shell()
  return os.getenv("SHELL") or "/bin/zsh"
end

-- WezTerm を GUI から起動すると PATH が最小限なので、login shell 経由で起動する
local function login_args(cmd, ...)
  return { shell(), "-lc", cmd, ... }
end

local function is_sidebar(p)
  return p:get_user_vars().claude_sidebar == "1"
end

local function find_sidebar(tab)
  for _, p in ipairs(tab:panes()) do
    if is_sidebar(p) then
      return p
    end
  end
  return nil
end

-- 分割の起点にする pane（サイドバー以外を優先する）
local function target_pane(tab)
  local active = tab:active_pane()
  if not is_sidebar(active) then
    return active
  end
  for _, p in ipairs(tab:panes()) do
    if not is_sidebar(p) then
      return p
    end
  end
  return active
end

-- Cmd+J: 無ければ左に開く / サイドバーにいれば閉じる / 他の pane にいればサイドバーへ移動
function M.toggle(win, pane)
  local tab = pane:tab()
  if tab == nil then
    return
  end
  local sidebar = find_sidebar(tab)
  if sidebar then
    if sidebar:pane_id() == pane:pane_id() then
      sidebar:send_text("q")
    else
      sidebar:activate()
    end
    return
  end
  local new_pane = pane:split({
    direction = "Left",
    size = WIDTH,
    top_level = true,
    cwd = workspace.pane_cwd(pane), -- 全体表示のとき今いるプロジェクトを先頭に出すため
    -- 今の workspace（owner/repo）の session だけに絞って表示させる
    args = login_args('exec python3 "$0" "$1"', SCRIPT, wezterm.mux.get_active_workspace()),
  })
  new_pane:activate()
end

-- プロジェクトの workspace で pane を分割して cmd を実行する。
-- workspace が無ければ作り、その最初の pane で実行する
local function open_in_workspace(win, pane, name, cwd, cmd)
  local args = login_args(cmd)
  for _, mux_win in ipairs(wezterm.mux.all_windows()) do
    if mux_win:get_workspace() == name then
      local new_pane = target_pane(mux_win:active_tab()):split({ direction = "Right", args = args, cwd = cwd })
      win:perform_action(act.SwitchToWorkspace({ name = name }), pane)
      new_pane:activate()
      return
    end
  end
  win:perform_action(act.SwitchToWorkspace({ name = name, spawn = { args = args, cwd = cwd } }), pane)
end

-- 指定 pid の claude が前面で動いている pane へ移動する。見つからなければ false
local function focus_pane_by_pid(win, pane, pid)
  for _, mux_win in ipairs(wezterm.mux.all_windows()) do
    for _, tab in ipairs(mux_win:tabs()) do
      for _, p in ipairs(tab:panes()) do
        local info = p:get_foreground_process_info()
        if info and info.pid == pid then
          win:perform_action(act.SwitchToWorkspace({ name = mux_win:get_workspace() }), pane)
          tab:activate()
          p:activate()
          return true
        end
      end
    end
  end
  return false
end

local function handle_action(win, pane, a)
  if type(a.group) ~= "string" or type(a.dir) ~= "string" then
    return
  end
  if a.op == "open" then
    if a.kind == "interactive" then
      -- 普段の pane で開いている session は、同じ会話を二重に開かないようその pane へ移動する
      if not focus_pane_by_pid(win, pane, a.pid) then
        win:toast_notification("WezTerm", "この WezTerm 内では見つかりません（別のターミナルで開いています）", nil, 3000)
      end
    elseif type(a.sessionId) == "string" and a.sessionId:match("^[%x-]+$") then
      -- 裏で動いている session も --resume で開けば attach される
      open_in_workspace(win, pane, a.group, a.dir, "exec claude --resume " .. a.sessionId)
    end
  elseif a.op == "new" then
    -- git worktree（<repo>/.claude/worktrees/<名前>）で新しい session を作る。名前が空なら自動生成
    if type(a.name) ~= "string" or (a.name ~= "" and not a.name:match("^[%w._-]+$")) then
      return
    end
    local cmd = a.name == "" and "exec claude --worktree" or ("exec claude --worktree " .. a.name)
    open_in_workspace(win, pane, a.group, a.dir, cmd)
  end
end

function M.setup()
  wezterm.on("user-var-changed", function(win, pane, name, value)
    -- サイドバー以外の pane からの依頼は受け付けない
    if name ~= "claude_sidebar_action" or not is_sidebar(pane) then
      return
    end
    local ok, a = pcall(wezterm.json_parse, value)
    if ok and type(a) == "table" then
      handle_action(win, pane, a)
    end
  end)
end

return M
