# Career-path Sankey

`study.json` describes how starting points (School, Childhood) flow through
subjects and fields into careers. Each node splits its weight evenly across
`links_to`, starting from `total_flow` shared by the level-0 nodes.

```sh
python3 scripts/sankey/sankey.py > flows.txt
```

Paste `flows.txt` into <https://sankeymatic.com/build/> to draw the diagram.
Pass another JSON file as the first argument to chart a different tree.
