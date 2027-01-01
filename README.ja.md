# AI1stMD

[English](https://github.com/ENDOH-R/ai-first-markdown/blob/main/README.md) · [デモ](https://endoh-r.github.io/ai-first-markdown/) · [日本語版ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.4.0/ai1stmd-0.4.0.zip) · [英語版ZIP](https://github.com/ENDOH-R/ai-first-markdown/releases/download/v0.4.0/ai1stmd-0.4.0-en.zip)

## Markdownを更新するだけで公開できる

たとえば、製品マニュアルの手順を1行直すとします。静的サイト生成ツールでMarkdownからHTMLを作る場合は、本文を修正し、サイトを再生成して、生成したファイルを公開します。

AI1stMDでは、**修正したMarkdownファイルをサーバーに上書きするだけ**です。配布ZIPに入っているビューアが、閲覧者のブラウザでMarkdownを読み込み、見出しや表、画像を表示します。本文の更新にビルドは不要です。

AIも同じMarkdownを直接取得できます。人が読むページとAIが読む原文を別々に更新する手間が省けます。サーバーは静的ファイルを配信するだけで、Rustやデータベースの導入も不要です。

[表示例](https://endoh-r.github.io/ai-first-markdown/?page=docs/guide.md) · [同じ文書のMarkdown原文](https://endoh-r.github.io/ai-first-markdown/docs/guide.md)

[![Markdownの整形表示を確認できる日本語デモを開く](https://raw.githubusercontent.com/ENDOH-R/ai-first-markdown/main/docs/viewer.png)](https://endoh-r.github.io/ai-first-markdown/)

## ファイルの配置

ZIPを解凍し、`site/index.md` を自分の文章に書き換えます。**`site/` の中身を、フォルダ構成ごと公開先に置きます。** トップページのURLが `https://example.com/` なら、`index.html` は `https://example.com/index.html` で開ける位置です。

```text
公開先/
├── index.html     ビューアの入口
├── index.md       トップページの本文
├── docs/          個別のMarkdown文書
├── assets/        画像など
├── llms.txt       AI向けの文書一覧
├── style.css      表示デザイン
├── viewer/        ビルド済みビューア
└── _headers       MIMEとセキュリティヘッダーの設定
```

`llms.txt` の `## Documents` 節に原文のリンクを並べると、ビューアの画面にも同じ順序の文書一覧が出ます。一覧に載せていない文書も `?page=` や本文のリンクから開け、一覧がない場合や壊れている場合も本文の表示は変わりません。

各見出しには、ビューアが本文から作る固定のIDが付き、見出しの脇のリンクから共有できます。レベル2・3の見出しはページ内の目次にも並び、選ぶとその位置へ移動します。共有URLは `…?page=docs/guide.md#h-x76f8-x5bfe-x30ea-x30f3-x30af` のように文書と見出しを組み合わせた形で、開いたときに該当の見出しへ移動します。IDは見出しの文字列から作るため、見出しを改名したり前に別の見出しを足したりすると、以前の共有URLは別の場所を指します（[利用ガイド](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.ja.md)参照）。

**文書検索・テーマ・コードのコピー**　検索欄に入力すると、ブラウザが一覧にある先頭50件の文書名と Markdown 原文（合計5 MiBまで）を検索します。日本語の一部や大文字・小文字を区別しない英単語で探せます。検索語は送信されません。原文を更新したら、ページを再読み込みして検索してください。ヘッダーの「テーマ」では自動・ライト・ダークを選べます。自動は端末の外観に従い、ブラウザが保存を許可していれば選択を記憶します。コード例は「コピー」で改行やインデントごとコピーできます。ブラウザがクリップボードを拒否した場合は、コードを選択して ⌘C または Ctrl+C でコピーしてください。

### 一般的なホスティング

FTPやファイルマネージャーで、公開フォルダ（例 `public_html/`）に `site/` の中身をアップロードします。ホストの設定で `site/_headers` のMIMEとセキュリティヘッダーを反映してください。既存サイトの一部として公開するなら、`public_html/manual/` に置くと `https://example.com/manual/` で開けます。

### GitHub Pages

公開用ブランチ（例 `gh-pages`）のルートに `site/` の中身と空の `.nojekyll` を置いてpushします。リポジトリの **Settings → Pages** で **Deploy from a branch** を選び、公開用ブランチと `/(root)` を指定して保存します。プロジェクトサイトのURLは `https://ユーザー名.github.io/リポジトリ名/` です。GitHub Pagesは `_headers` を解釈しません。同梱のセキュリティヘッダーが必要な場合は、応答ヘッダーを設定できるホストまたはプロキシを使ってください。

### Cloudflare Pages

Pagesの **Direct Upload** でプロジェクトを作成し、解凍した `site/` フォルダをドラッグ＆ドロップして公開します。公開先は `https://プロジェクト名.pages.dev/` です。Cloudflare Pagesは `_headers` を読み、このパッケージのMIMEとセキュリティヘッダーを適用します。公開後に `curl -sSI` で確認してください。

## AI1stMDの利点

1. **人とAIが同じ原文を参照できる。** マニュアルの手順を直すと、読者がブラウザで見る内容とAIが取得するMarkdownの両方に修正が反映されます。
2. **文書が増えても更新が手軽。** 100ページのうち1ページの誤字を直す場合も、差し替えるのはその1ファイルだけです。
3. **AIに必要な文書を案内できる。** [llms.txt](https://endoh-r.github.io/ai-first-markdown/llms.txt) に用途別のリンクをまとめれば、対応するツールは必要な原文を直接取得できます。
4. **公開先を選びやすい。** 普段使っているWebサーバーの一角で始められます。移転するときも同じフォルダ構成を使えます。
5. **書いた文書を長く活用できる。** 本文は通常のMarkdownです。目次や見出しの共有、文書検索に同じ原稿を使え、別のツールでも編集できます。

---

[利用・開発ガイド](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.ja.md) で文書の追加、Obsidian形式のリンクの設定、配信設定、ローカルでの確認、ビルド、テスト、ライセンスを紹介しています。セキュリティ報告は[セキュリティ方針](SECURITY.md)に従ってください。
