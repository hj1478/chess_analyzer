index.json: every named opening and variation, from https://huggingface.co/datasets/Lichess/chess-openings
tree.json: the positions on the way to them, and what people play there, counted in 982,303 rated blitz, rapid and
classical games: the first 500 MB of Lichess's games of November 2026, https://database.lichess.org
Both sources are in the public domain (CC0). The scores and best answers are Stockfish 16's, at depth 14.
get_openings.py made these two files. ideas.json was written by hand.
