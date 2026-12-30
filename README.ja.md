# AI1stMD

[English](README.md) · 作者 [ENDOH-R](https://github.com/ENDOH-R)

Markdownを一度公開すれば、AIはHTTPで原文を直接取得でき、人間はブラウザで同じ文書の整形表示と原文を切り替えられます。

**開発状況**　Rust/WebAssembly版は開発初期の段階です。実行可能なビューアはまだ公開していません。

## 配信の仕組み

| 読者 | 予定する取得経路 |
|---|---|
| AI・HTTPクライアント | llms.txt → docs/guide.md |
| ブラウザ | index.html?page=docs/guide.md → Rust/WASMビューア → docs/guide.md |

ビューアは配布前にビルドします。本文の更新はMarkdownの差し替えだけで済みます。ページの追加・削除に合わせて、必要な目次リンクをllms.txtで手動更新します。静的ホストで配信でき、DBやアプリケーションサーバは不要です。

## 開発資料

[設計書](DESIGN.md) · [開発計画と受け入れ試験](PLAN.md) · [実装担当AIへの指示](AGENTS.md) · [セキュリティ方針](SECURITY.md)

## ライセンス

[MIT](LICENSE-MIT) または [Apache-2.0](LICENSE-APACHE) を選択できます。第三者の配布物にはそれぞれのライセンスが適用されます。
