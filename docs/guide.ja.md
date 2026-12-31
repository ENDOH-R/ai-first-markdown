# AI1stMD 利用・開発ガイド

[README](../README.ja.md) · [English](guide.md)

## ローカルで試す

1. 空のフォルダに展開し、その中で `python3 -m http.server 8000 --bind 127.0.0.1 --directory site` を実行して[ローカルデモ](http://127.0.0.1:8000/)を開きます。ビューアは同梱済みです。`file://` での直接表示には対応していません。
2. `site/index.md` を編集し、`site/docs/` にMarkdownを追加して `site/llms.txt` を更新します。再読み込みで反映され、ビルドは不要です。
3. ルートまたはサブディレクトリに **`site/` の中身だけ** を配置します。全ファイルが公開されるので、下書きや秘密情報は別の場所に保管してください。`site/_headers` のMIMEとセキュリティヘッダーの設定を配備先のパスとホストの仕様に合わせ（配信設定の詳細は下記を参照）、WASMを `application/wasm`、Markdownを `text/markdown; charset=utf-8` で配信します。文書のリダイレクトは避けてください。
4. 再配布時は両ライセンスと `THIRD-PARTY-NOTICES.txt` を同梱してください。

ビューアにはJavaScriptとWebAssemblyが必要です。起動スクリプトが8秒以内に始まらない場合、またはWASM初期化が15秒以内に終わらない場合は、原文と `llms.txt` への案内を表示します。期限後に初期化が完了しても、その案内を上書きせず本文も取得しません。原文と目次はJavaScriptなしで直接取得できます。

## 文書を追加する

`site/docs/notes.md` を作り、`site/index.md` に `[ノート](./docs/notes.md)` と書きます。ビューアでは `?page=docs/notes.md` で開きます。AI向けの目次 `site/llms.txt` には原文へのリンク `[ノート](./docs/notes.md)` を追加します。画像を `site/assets/photo.jpg` に置いた場合、ノート内では `![写真の説明](../assets/photo.jpg)` と書きます。

## 配信設定と公開後の確認

公開するのは **展開した `site/` の中身だけ** です。リポジトリ直下やZIPそのものを公開しないでください。`index.html`、Markdown、`llms.txt`、素材、`viewer/` を同じツリーに置きます。シェルは相対URLを使い、`index.html` のあるディレクトリを配備基点にするため、ホストのルートでも `/project/` のようなサブディレクトリでも動作します。`?page=...` をHTMLへ書き換えないでください。

### 一般的なホスティング

公開先の設定で、Markdownは `text/markdown; charset=utf-8`、目次は `text/plain; charset=utf-8`、WASMは `application/wasm` で配信します。ホストが任意の応答ヘッダーを設定できる場合は、`site/_headers` のセキュリティヘッダーも反映します。公開先のURLに `index.md` と `docs/guide.md` をそれぞれ追加して、原文が直接取得できることを確認します。

### GitHub Pages

- 展開した `site/` の中身を公開します。GitHub Actionsでは、そのディレクトリをPages成果物としてアップロードし（例：`actions/upload-pages-artifact` の `path: site`）、`actions/deploy-pages` で配備します。ブランチ公開では、公開用ブランチのルートまたはその `/docs` に中身を置き、リポジトリ直下をPagesの公開元に指定しないでください。ブランチ公開では公開ツリーに空の `.nojekyll` を置き、MarkdownがJekyllのページとして処理されないようにします。
- プロジェクトサイトは `https://<owner>.github.io/<repo>/`、ユーザー／組織サイトは `https://<owner>.github.io/` に配備されます。どちらの基点も相対パスで動作します。独自ドメインはホスト名だけを変え、ビューアの相対パス規則は変わりません。
- GitHub Pagesは `_headers` を解釈せず、MIMEと応答ヘッダーをホスト側で決めます。`.md` のURLはHTMLへ変換したページではなく元のMarkdownを返す必要があります。実際の `Content-Type` を確認し、必要な型やセキュリティヘッダーを設定できない場合は、応答ヘッダーを設定できるホストまたはプロキシを選んでください。
- `https://<owner>.github.io/<repo>/`、`.../?page=docs/guide.md`、`.../index.md`、`.../llms.txt`、`.../viewer/ai1stmd_bg.wasm` を確認します。ルート配備では `/<repo>` を省きます。MarkdownのURLは `curl -sSI` で確認し、`.html` への転送がないことも確かめます。

### Cloudflare Pages

- リポジトリを接続する場合はビルドコマンドを空にし、出力ディレクトリを `site` にします。または、展開した `site/` の中身をDirect Uploadで配備します。`index.html` は余分な `site/` 階層の下ではなく、配備ルート直下に置きます。
- 通常は `https://<project>.pages.dev/` または独自ドメインのルートで公開されます。ビューアはサブディレクトリ基点にも対応しますが、Cloudflare Pages自体がその基点を提供するわけではありません。プロキシで `/project/` の下に置く場合は、ツリーを分割せず、全URLを再試験してください。
- Cloudflare Pagesは配備ルートの `_headers` を読みます。サイトをサブパスに置く場合は、`_headers` の絶対パスのパターンを調整してください。同梱ファイルはMIMEに加え、`X-Content-Type-Options`、`Referrer-Policy`、`Permissions-Policy`、`X-Frame-Options`、`frame-ancestors` CSPを設定します。`Content-Type` は拡張子から設定・正規化される場合があるため、ヘッダーの上書きが受け入れられたと仮定せず、配備後の応答を確認します。
- `https://<project>.pages.dev/`、`.../?page=docs/guide.md`、`.../index.md`、`.../llms.txt`、`.../viewer/ai1stmd_bg.wasm` を確認します。`curl -sSI` で `text/markdown; charset=utf-8`、`text/plain; charset=utf-8`、`application/wasm` を確かめ、Markdownが転送やHTML表示になっていないことも確認します。

## リポジトリから配布ZIPを作る

Python 3.9以上、Rust、後述のWASMターゲットと対応版wasm-bindgen CLIを用意し、`python3 -B scripts/package.py` を実行します。バインディングを再生成し、`dist/ai1stmd-<version>.zip` の空フォルダへの展開、危険なZIP内パスの拒否、同一入力からのバイト単位の再現性を検証します。ChromeとcurlのあるmacOSでは `--browser` を付けると展開したファイルを試験できます。CIではこの試験、検証済みZIPのワークフロー成果物への保存、固定したactionリビジョンとツール版による独立した依存監査を実行します。リリースの自動公開は行いません。以降のビルド・試験手順はソース一式がある場合に使います。

## リポジトリ構成

| パス | 役割 |
| --- | --- |
| `crates/core` | UTF-8/BOM処理、Markdown解析、URL検証（ブラウザ非依存） |
| `crates/viewer` | wasm-bindgenによるビューア。DOMは `createElement` と `textContent` だけで構築 |
| `site/` | 静的シェル、サンプル文書、CSS、起動スクリプト。公開対象はこの中身だけ |

`?page=docs/guide.md` で文書を選びます。本文の相対リンクと画像は表示中の文書を基準に解決し、配備基点の外へは出ません。不正な `page` は文書を取得する前に拒否します。テーマ切替と検索は後の段階で実装します。

## 試験

```sh
cargo test
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
python3 -B -m unittest discover -s tests
```

Pythonの配布試験は、空フォルダへの展開、危険なZIPエントリと重複の拒否、バイト単位の再現性、公開ファイル一覧、第三者ライセンス表示を確認します。ブラウザもネットワークも不要です。

## ビューアをビルドして配信する

ビルド済みWASMはリポジトリに含めていません。`site/` を配信する前にビルドしてください。

```sh
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.131   # Cargo.lock の wasm-bindgen と一致させる
cargo build -p ai1stmd-viewer --release --target wasm32-unknown-unknown
wasm-bindgen target/wasm32-unknown-unknown/release/ai1stmd.wasm \
  --target web --no-typescript --out-dir site/viewer --out-name ai1stmd
python3 -m http.server -d site 8000 --bind 127.0.0.1
```

[ビューア](http://127.0.0.1:8000/)、[階層ページ](http://127.0.0.1:8000/?page=docs/guide.md)、[原文](http://127.0.0.1:8000/index.md)、[llms.txt](http://127.0.0.1:8000/llms.txt) を見比べられます。Pythonの簡易サーバは `charset=utf-8` を付けません。配備時は `site/_headers` に記載したMIMEとセキュリティヘッダーを設定してください。

パスの検証後は、読み込みに失敗した場合も「原文ファイル」が対象文書を指します。JavaScript無効時やパスの検証前・検証失敗時は「トップの原文」から `index.md` を開けます。

Google ChromeをインストールしたmacOSで、リポジトリ直下から `python3 -B tests/browser/run_tests.py` を実行すると、`site/` の一時コピーを `127.0.0.1:18741` で配信し、一時プロファイルでブラウザ試験を行います。10秒遅延しても成功する初期化と、15秒の期限後に応答する初期化（案内を維持し、Markdownを取得しない）を含みます。

上限は文書1MiB、ネスト64段です。ページ指定と本文のローカル参照はASCIIに限り、ローカルのクエリ・フラグメントはMVPでは未対応です。生HTMLは文字として表示し、外部画像と `http`/`https` 以外のスキームのリンクは画像・リンクとして描画しません。

## セキュリティ

脆弱性の報告方法は[セキュリティ方針](https://github.com/ENDOH-R/ai-first-markdown/blob/main/SECURITY.md)に従ってください。`site/` に置いたファイルは直接配信され得るため、下書き、認証情報、その他の秘密情報を置かないでください。

## ライセンス

[MIT](../LICENSE-MIT) または [Apache-2.0](../LICENSE-APACHE) を選択できます。第三者の配布物にはそれぞれのライセンスが適用されます。
