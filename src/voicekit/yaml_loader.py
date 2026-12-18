import yaml


class ScenarioLoader(yaml.SafeLoader):
    """Do not silently discard an earlier assertion when a YAML key repeats."""

    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep=deep)
        if len(result) != len(node.value):
            raise ValueError("Duplicate scenario key")
        return result
