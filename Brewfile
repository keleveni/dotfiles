# 依存パッケージの宣言。`brew bundle --file=Brewfile` で一括インストール。

# --- CLI ツール ---
# neovim / git / gh / ghq / fzf / ripgrep / fd / starship は Nix（keleveni/nix-config の
# home/common.nix）で管理する。ここには書かない。
# mise は依存の direnv が Darwin のバイナリキャッシュに無くビルドが止まるため Homebrew のまま。
brew "mise"       # 言語ランタイム・開発 CLI はリポジトリごとの mise.toml で管理（nvim が PATH に追加）

# --- GUI / フォント ---
cask "wezterm"                       # ターミナルエミュレータ（多重化内蔵）
cask "font-jetbrains-mono-nerd-font" # 等幅 + アイコン
cask "font-noto-sans-jp"             # 日本語フォント
