# AI1stMD 利用・開発ガイド

[README](../README.ja.md) · [English](guide.md)

## ローカルで試す

1. 空のフォルダに展開し、その中で `python3 -m http.server 8000 --bind 127.0.0.1 --directory site` を実行して[ローカルデモ](http://127.0.0.1:8000/)を開きます。ビューアは同梱済みです。`file://` での直接表示には対応していません。
2. `site/index.md` を編集し、`site/docs/` にMarkdownを追加して `site/llms.txt` を更新します。再読み込みで反映され、ビルドは不要です。
3. ルートまたはサブディレクトリに **`site/` の中身だけ** を配置します。全ファイルが公開されるので、下書きや秘密情報は別の場所に保管してください。`site/_headers` のMIMEとセキュリティヘッダーの設定を配備先のパスとホストの仕様に合わせ（配信設定の詳細は下記を参照）、WASMを `application/wasm`、Markdownを `text/markdown; charset=utf-8` で配信します。文書のリダイレクトは避けてください。
4. 再配布時は両ライセンスと `THIRD-PARTY-NOTICES.txt` を同梱してください。

ビューアにはJavaScriptとWebAssemblyが必要です。起動スクリプトが8秒以内に始まらない場合、またはWASM初期化が15秒以内に終わらない場合は、原文と `llms.txt` への案内を表示します。期限後に初期化が完了しても、その案内を上書きせず本文も取得しません。原文と目次はJavaScriptなしで直接取得できます。

## 検索・テーマ・コピーを使う

これらの機能は v0.3.0 から使えます。

- **文書検索**　検索欄に入力すると、一覧の文書名と原文をブラウザ内で検索します。対象は先頭50件、合計5 MiBまでです。本文を更新したらページを再読み込みしてください。
- **テーマ**　初期設定の「自動」は端末の外観に合わせて切り替わります。「ライト」「ダーク」で固定できます。ブラウザが保存を許可していれば、同じオリジンの次のページでも選択が引き継がれます。
- **コードのコピー**　整形表示でコード例の「コピー」を押すと、改行とインデントを含めてコピーできます。書き込みが許可されない場合は、選択されたコードを ⌘C または Ctrl+C でコピーしてください。

## 文書を追加する

`site/docs/notes.md` を作り、`site/index.md` に `[ノート](./docs/notes.md)` と書きます。ビューアでは `?page=docs/notes.md` で開きます。AI向けの目次 `site/llms.txt` には原文へのリンク `[ノート](./docs/notes.md)` を追加します。画像を `site/assets/photo.jpg` に置いた場合、ノート内では `![写真の説明](../assets/photo.jpg)` と書きます。

`site/llms.txt` の `## Documents` 節に足したリンクが、そのまま画面の文書一覧になります。一覧は表示のたびに、本文と並行して `llms.txt` だけを取得して組み立てます。外部URL、絶対パス、`.md` 以外、クエリやフラグメント付きのリンクは無視され、一覧に載せていない文書も `?page=` や本文のリンクから開けます。`llms.txt` がない、空、書式が壊れている、64KiBを超える場合でも、一覧を隠すだけで本文と原文の表示は変わりません。表示中の文書は一覧の中で太字と下線で示し、スマートフォンでは見出しを押すと開閉できます。

一覧に載るのは先着50件までです。同じ宛先の重複は最初の1件だけを採用し、51件目以降は表示しません。表示名が120文字を超える場合は `…` で省略します。一覧から外れた文書も、`llms.txt` の原文、`?page=...` の直接リンク、本文中のリンクからは変わらず開けます。

### 製品マニュアルの手順を更新する

`site/docs/` に、架空のデスクライトの説明書を2ファイル作ります。

- `操作手順.md` に `# 設置と点灯` と書き、空行の後に「丸いボタンを押すと点灯します。」と書きます。
- `care.md` に `## 毎日のお手入れ` と書き、空行の後に「乾いた柔らかい布でレンズを円を描くように拭きます。」と書きます。

`site/llms.txt` の既存の `## Documents` 節に次の2行を追加します。日本語のファイル名はそのまま書けます。

```markdown
- [設置](./docs/操作手順.md)
- [お手入れ](./docs/care.md)
```

一覧から「設置」を開き、検索欄に「円を描くように」と入力します。結果から「お手入れ」を開き、「毎日のお手入れ」の脇の `#` を押してアドレスバーの URL を共有します。

「円を描くように拭きます」を「一定方向に拭きます」に変えたら、公開先の `docs/care.md` だけを差し替えます。見出しを変えなければ同じ URL を使えます。開いたままのページでは、再読み込みしてから「一定方向に」を検索し、原文リンクでも更新を確認してください。

## Obsidian形式の文書リンクを使う

v0.4.0から、Obsidianで書いた文書リンクをそのまま使えます。初期設定では無効です。試すには、配布ZIPを展開して次の操作をします。

1. `site/index.html` の冒頭の `<html lang="ja">` を `<html lang="ja" data-wikilinks="true">` に変更します。英語版では `lang="en"` を保ちます。
2. `site/index.md` に `[[docs/guide|使い方]]` と書き、サイトを再読み込みします。「使い方」を押すと `site/docs/guide.md` が開きます。原文表示では二重の角括弧を含む記法を確認できます。
3. 無効に戻すには `data-wikilinks` 属性を削除して再読み込みします。

`[[docs/guide]]` や `[[docs/guide.md]]` も同じ文書を開きます。別名を省くと括弧内のパスを表示します。通常のMarkdownリンクは現在の文書を基準にしますが、二重の角括弧では、どのページからも `site/` を起点に書きます。直下の文書には `[[index.md]]` のように拡張子を付けてください。

日本語のパスも使えます。たとえば `[[docs/操作手順|手順を読む]]` は `site/docs/操作手順.md` を開きます。別名は空にせず、区切りの `|` は1つだけ使います。ファイル名にピリオドがある場合は `[[docs/v1.2.md]]` のように拡張子まで書いてください。

ファイル名だけの `[[guide]]` からフォルダを探すことはありません。埋め込み `![[docs/guide]]`、見出し指定、外部URLには対応していません。見出しへの移動や `llms.txt` では通常のMarkdownリンクを使ってください。

## 見出しのリンクとページ内目次

ビューアは各見出しに、本文の文字列から作る固定のIDを付けます。見出しの右に現れる `#` のリンクを押すと、その見出しへの共有URLがアドレス欄に入ります。断片付きのURLは `?page=docs/guide.md#h-x76f8-x5bfe-x30ea-x30f3-x30af` の形で、開いたときに該当の見出しへ移動します。本文には `[相対リンク](#h-x76f8-x5bfe-x30ea-x30f3-x30af)` や `[次の文書の先頭](./next.md#h-x6b21-x306e-x6587-x66f8)` のように書けます。`#` 以降は取得先に含めず、未知のIDは無視して本文をそのまま表示します。表示中の文書の名前を見出しの断片の前に書いたリンク（`./index.md` や `./guide.md`）も同じ文書内の移動として扱い、本文を取り直しません。

IDの規則は次のとおりです。

- 接頭辞は `h-`。ASCIIの英字と数字は小文字にし、連続する範囲を1区間とします（`Phase 4D` → `h-phase-4d`）。
- かな・漢字・全角英数などASCII以外の英数字は、`x` とコードポイントの小文字16進で表します（`仕組み` → `h-x4ed5-x7d44-x307f`）。
- 句読点・記号・空白は区間の区切りで、英数字が残らない見出しは `h-section` になります。
- 同じIDになる見出しには文書順に `-2`、`-3` を付けます。

レベル2と3の見出しはページ内の目次にも並びます。広い画面では開いた状態、幅600px以下では閉じた状態で始まり、見出しを押すと開閉できます。目次と見出しのリンクはキーボードでも操作でき、移動しても文書を取り直しません。戻る・進むで前の見出しと元の位置に戻ります。

IDは見出しの文字列から作るため、**見出しを改名する、前に別の見出しを挿入する、同名見出しの順序を変えると、以前の共有URLは別の見出しを指すか無効になります。** 長く共有したい節は、見出しの文言を変えない運用にしてください。IDを手動で指定する記法はありません。目次に載るのは先着の見出しのみで、見出しの数に上限はありませんが、ラベルは120文字で `…` に省略します。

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
- Cloudflare Pagesは配備ルートの `_headers` を読みます。サイトをサブパスに置く場合は、`_headers` の絶対パスのパターンを調整してください。同梱ファイルはMIMEに加え、`X-Content-Type-Options`、`Referrer-Policy`、`Permissions-Policy`、`X-Frame-Options` と、`default-src 'self'`・`script-src 'self' 'wasm-unsafe-eval'`・`frame-ancestors 'none'` を含む完全なCSPを設定します。HTMLのmeta CSPも同じ許可リストで、head内のscriptより前にあります。`_headers` を解釈しないホストではmeta CSPだけが実効ポリシーになるため、配布ZIPの生成時に両方を検査します。`Content-Type` は拡張子から設定・正規化される場合があるため、ヘッダーの上書きが受け入れられたと仮定せず、配備後の応答を確認します。
- `https://<project>.pages.dev/`、`.../?page=docs/guide.md`、`.../index.md`、`.../llms.txt`、`.../viewer/ai1stmd_bg.wasm` を確認します。`curl -sSI` で `text/markdown; charset=utf-8`、`text/plain; charset=utf-8`、`application/wasm` を確かめ、Markdownが転送やHTML表示になっていないことも確認します。

## リポジトリから配布ZIPを作る

Python 3.9以上、Rust、後述のWASMターゲットと対応版wasm-bindgen CLIを用意し、`python3 -B scripts/package.py --lang all` を実行します。1つのチェックアウトから、`Cargo.toml` の作業領域版番号だけを参照して、日本語版 `dist/ai1stmd-<version>.zip` と英語版 `dist/ai1stmd-<version>-en.zip` の両方を生成します。`--lang ja` または `--lang en` で片方だけを作れます。

バインディングは実行ごとに1回だけビルドして両言語で共用します。日本語のページは `site/`、英語のページは `docs/demo-en/` から取り、`_headers`、`style.css`、起動スクリプトは共通です。言語ごとに次を検査します。

- 同梱物が想定どおりであること（README、`SECURITY.md`、両ライセンス、`THIRD-PARTY-NOTICES.txt`、生成したWASMを含む `site/` のツリー）
- 非公開メモ、`*.rs`、`*.toml`、`Cargo.lock`、`target/`、`dist/`、`translations.json` が混入していないこと
- MarkdownとHTMLの相対リンク・画像がすべてZIP内で解決すること（外部に公開済みのものは絶対URLを使うため、配布済み版へのリンクは切れません）
- `_headers` のMIMEとセキュリティヘッダーが残り、シェルの `lang` 属性と起動失敗の案内が言語と一致すること
- 空フォルダへの展開で全ファイルが一致し、CRCが正しく、2回目の生成がバイト単位で同一であること

ChromeとcurlのあるmacOSでは `--browser` を付けると、言語ごとに `tests/browser/check_language.py`、日本語ではさらに `tests/browser/run_tests.py` を実行します。各言語が単独で起動し、配備ルートと `/project/` の両基点で、通常画面・存在しない文書（HTTP 404）・拒否した `page`・起動失敗のすべてが同じ言語で案内し、原文リンクを保つことを確認します。

両言語は同じWASMを同梱します。ビューアは `document.documentElement.lang` を読み、`crates/viewer/src/i18n.rs` にコンパイル時に埋め込んだ文言表を選びます。訳の欠落はコンパイルエラーになります。表示言語の追加はこの表とシェルHTMLの編集だけで、配布スクリプトはRustソースを書き換えず、公開済みデモにも依存しません。CIではこの試験、検証済みZIP2種のワークフロー成果物への保存、固定したactionリビジョンとツール版による独立した依存監査を実行します。リリースの自動公開は行いません。以降のビルド・試験手順はソース一式がある場合に使います。

## リポジトリ構成

| パス | 役割 |
| --- | --- |
| `crates/core` | UTF-8/BOM処理、Markdown解析、URL検証（ブラウザ非依存） |
| `crates/viewer` | wasm-bindgenによるビューア。DOMは `createElement` と `textContent` だけで構築 |
| `site/` | 静的シェル、サンプル文書、CSS、起動スクリプト。公開対象はこの中身だけ |

`?page=docs/guide.md` で文書を選びます。本文の相対リンクと画像は表示中の文書を基準に解決し、配備基点の外へは出ません。不正な `page` は文書を取得する前に拒否します。

## 試験

```sh
cargo test
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
python3 -B -m unittest discover -s tests
```

Pythonの配布試験は、空フォルダへの展開、危険なZIPエントリと重複の拒否、バイト単位の再現性、言語別の同梱一覧、ZIP名、非公開パスの拒否、内部リンク（各 `llms.txt` とシェルの `?page=` を含む）、シェルの言語表示、第三者ライセンス表示、同梱 `llms.txt` と画面の文書一覧の一致、`check_language.py` と同梱シェルの一致を確認します。ブラウザもネットワークも不要です。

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

Google ChromeをインストールしたmacOSで、リポジトリ直下から `python3 -B tests/browser/run_tests.py` を実行すると、`site/` の一時コピーを `127.0.0.1:18741` で配信し、一時プロファイルでブラウザ試験を行います。10秒遅延しても成功する初期化と、15秒の期限後に応答する初期化（案内を維持し、Markdownを取得しない）を含みます。展開済みZIPの片方だけを確認する場合は `python3 -B tests/browser/check_language.py --site <siteのパス> --lang ja`（英語は `en`）を実行します。

上限は文書1MiB、ネスト64段です。ページ指定と本文のローカル参照には、ASCIIの英数字・`-`・`_`・`.`のほか、ひらがな・カタカナ・長音符・漢字を使えます。結合文字、中黒や句読点、空白その他の文字は拒否し、名前を正規化しないため、URLのバイト列がそのままサーバー上のファイル名になります。手書きのリンクでは `?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md` のように日本語名を符号化してください（ビューアが生成するリンクは符号化済みです）。ローカルのクエリ・フラグメントはMVPでは未対応です。生HTMLは文字として表示し、外部画像と `http`/`https` 以外のスキームのリンクは画像・リンクとして描画しません。

## セキュリティ

脆弱性の報告方法は[セキュリティ方針](https://github.com/ENDOH-R/ai-first-markdown/blob/main/SECURITY.md)に従ってください。`site/` に置いたファイルは直接配信され得るため、下書き、認証情報、その他の秘密情報を置かないでください。

## ライセンス

[MIT](../LICENSE-MIT) または [Apache-2.0](../LICENSE-APACHE) を選択できます。第三者の配布物にはそれぞれのライセンスが適用されます。
