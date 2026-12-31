# セキュリティ方針 / Security Policy

## サポート / Support

現在は開発段階で、サポート対象のリリースはありません。最新の `main` を対象に確認します。

This project is in development, and no release is currently supported. Security reports are reviewed against the latest `main`.

## 公開範囲 / Public scope

- 配信対象に置いたファイルは原文のまま取得できます。目次からリンクしていないファイルも同様です。秘密情報や下書きを公開ディレクトリに含めないでください。
- ビューアの表示制限は、原文や添付ファイルを直接開いた場合には働きません。公開する素材とリンク先を確認してください。
- URL検証、描画、外部通信、配備時の確認事項は[利用・開発ガイド](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.ja.md)を参照してください。

- Every file placed in the published directory can be fetched verbatim, including files that are not linked from the table of contents. Do not put secrets or drafts there.
- Viewer restrictions do not apply when the source Markdown or an attachment is opened directly. Review published material and its links.
- See the [user and developer guide](https://github.com/ENDOH-R/ai-first-markdown/blob/main/docs/guide.md) for URL validation, rendering, external requests, and deployment checks.

## 問題の報告 / Reporting a vulnerability

GitHubの **Security** タブに **Report a vulnerability** が表示される場合は、そこから非公開で報告してください。表示されない場合は、公開Issueに悪用可能な再現手順や秘密情報を書かず、リポジトリ管理者へ非公開の連絡方法を問い合わせてください。

If **Report a vulnerability** is available under the GitHub **Security** tab, report the issue there privately. If it is not available, do not post exploit details or secrets in a public issue; ask the repository maintainers for a private contact method instead.

報告には、対象の版またはコミット、ブラウザとOS、影響範囲、機密情報を除いた最小の再現例を含めてください。調査と修正の間は、公開Issueでの詳細な議論を避けてください。

Include the affected version or commit, browser and OS, impact, and a minimal reproduction without confidential information. Avoid detailed public discussion while the report is being investigated and fixed.
