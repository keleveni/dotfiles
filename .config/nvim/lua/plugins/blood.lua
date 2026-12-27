return {
  "anomalyco/blood",
  init = function(plugin)
    vim.opt.rtp:append(plugin.dir .. "/editors/nvim")
    vim.filetype.add({
      extension = {
        blood = "blood",
      },
    })
  end,
  config = function()
    -- Tree-sitter パーサー登録（nvim-treesitter main ブランチ向け）
    vim.api.nvim_create_autocmd("User", {
      pattern = "TSUpdate",
      callback = function()
        require("nvim-treesitter.parsers").blood = {
          install_info = {
            url = "https://github.com/anomalyco/tree-sitter-blood",
          },
        }
      end,
    })

    -- blood lsp（PATH または ~/.blood/bin/blood が存在する場合に有効化）
    local blood_bin = vim.fn.executable("blood") == 1 and "blood" or vim.fn.expand("~/.blood/bin/blood")
    if vim.fn.executable(blood_bin) == 1 then
      vim.lsp.config("blood", {
        cmd = { blood_bin, "lsp" },
        filetypes = { "blood" },
        root_dir = function(bufnr, on_dir)
          local name = vim.api.nvim_buf_get_name(bufnr)
          local root = vim.fs.root(name, "workspace.blood")
            or vim.fs.root(name, "package.blood")
            or vim.fs.root(name, ".git")
          if root then
            on_dir(root)
          end
        end,
      })
      vim.lsp.enable("blood")
    end
  end,
}
