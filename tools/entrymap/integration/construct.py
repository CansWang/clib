"""Small apragma build graph; the recipe wrapper is explicit in its command."""
import json
from pathlib import Path
import shlex

from apragma.graph_builder import Graph, Node


def construct(config_path):
    config = json.loads(Path(config_path).read_text())
    recipe = [config["recipe"], "--library", config["library"],
              "--format", config["format"], "--output", config["results"]]
    if config["traced"]:
        command = [config["tool_python"], "-m", "entrymap", "trace",
                   "--python", config["python"], "--repo", config["repo"],
                   "--source", str(Path(config["recipe"]).parent),
                   "--source", config["library"], "--output", config["report"],
                   "--label", config["label"] + "-recipe", "--timeout", "120", "--", *recipe]
    else:
        command = [config["python"], "-B", *recipe]
    graph = Graph()
    graph.add_node(Node({"name": "size", "inputs": [], "outputs": [],
                         "source": config["node_source"], "commands": [shlex.join(command)]}))
    return graph
