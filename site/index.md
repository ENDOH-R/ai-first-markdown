# AI1stMD

AI1stMD は、**Markdown を本文の唯一の正本**として配信する静的サイト用のビューアです。
AI は `index.md` をそのまま取得でき、人間はブラウザで同じ原文を整形して読めます。

[利用ガイド](./docs/guide.md) · [概要](./docs/overview.md) · [GitHub](https://github.com/ENDOH-R/ai-first-markdown)

## 仕組み

| 読者 | 取得経路 |
| --- | --- |
| AI・HTTPクライアント | `llms.txt` → `index.md` を直接取得 |
| 人間のブラウザ | `index.html` → Rust/WASM ビューア → 対象のMarkdown |

ビューアは配布前にビルドします。本文の更新は Markdown の差し替えだけで済み、
HTML の生成や WASM の再コンパイルは不要です。

## 表示確認用の要素

- [x] 見出し、段落、引用
- [x] 表、タスクリスト
- [x] コードブロックとインラインコード
- [x] リンクと画像（下に例があります）

### コード

```rust
fn main() {
    println!("Markdown が正本です");
}
```

### 画像

![AI1stMD の構成図](./assets/flow.svg)

### 生HTMLの扱い

次のタグは実行されず、文字として表示されます。

<b>このタグは文字として表示されます</b>

## 複数ページ

- [利用ガイド](./docs/guide.md)
- [概要](./docs/overview.md)

## 原文と目次

- [Markdown原文](./index.md)
- [AI向け目次](./llms.txt)
