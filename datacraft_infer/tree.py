"""Reads example records into a tree of fields. Moved from datacraft.infer.

The one change from datacraft 0.14 is that the function applied to a leaf also
gets the path of the leaf, so that a field can be reported and masked by path.
"""
from collections import Counter
from typing import Any, Callable, Dict, List, Tuple, Union

Path = Tuple[str, ...]


class _TreeNode:
    def __init__(self, key: Union[str, None] = None):
        self.key = key
        self.children: Dict[str, '_TreeNode'] = {}
        self.values: List[Union[int, float, str, list, None]] = []
        self.subtree: Union[None, _Tree] = None
        self.child_tree_sizes: list = []

    def is_leaf(self) -> bool:
        """Return True if the node is a leaf, otherwise False."""
        return len(self.children) == 0 and self.subtree is None

    def has_nested_children(self) -> bool:
        """Return True if the children are nested objects, otherwise False."""
        return self.subtree is not None


class _Tree:
    NESTED = "nested"

    def __init__(self):
        self.root = _TreeNode()

    def insert(self, data_dict: Dict[str, Any], node: Union[_TreeNode, None] = None) -> None:
        """Insert one record, or one nested object, into the tree."""
        if node is None:
            node = self.root

        for key, value in data_dict.items():
            if self._is_nested_object(value):
                self._handle_nested_object(node, key, value)
            else:
                self._insert_child_node(node, key, value)

    def _is_nested_object(self, value: Any) -> bool:
        return isinstance(value, list) and len(value) > 0 and isinstance(value[0], dict)

    def _handle_nested_object(self, node: _TreeNode, key: str, value: Any):
        child_node = self._get_or_create_child_node(node, key)
        subtree = self._get_or_create_subtree(child_node)
        for data in value:
            subtree.insert(data)  # type: ignore
        child_node.child_tree_sizes.append(len(value))

    def _get_or_create_child_node(self, node: _TreeNode, key: str) -> _TreeNode:
        if key not in node.children:
            node.children[key] = _TreeNode(key=key)
        return node.children[key]

    def _get_or_create_subtree(self, node: _TreeNode):
        if node.subtree is None:
            node.subtree = _Tree()
        return node.subtree

    def _insert_child_node(self, node: _TreeNode, key: str, value: Any):
        if key not in node.children:
            node.children[key] = _TreeNode(key=key)

        if isinstance(value, (int, float, str, list, bool)) or value is None:
            node.children[key].values.append(value)
        else:
            self.insert(value, node=node.children[key])

    def to_spec(self, node: Union[_TreeNode, None] = None, func: Union[Callable, None] = None,
                path: Path = ()) -> dict:
        """
        Convert the tree or subtree to a Data Spec.

        Args:
            node: Node at which to start conversion. Defaults to the root.
            func: Function of (key, values, path) to apply to each leaf.
            path: keys from the root down to the node
        """
        if node is None:
            node = self.root

        if node.has_nested_children():
            return self._nested_child_to_spec(node, func, path)

        return {key: self._child_to_spec(child, func, path + (key,)) for key, child in node.children.items()}

    def _nested_child_to_spec(self, node: _TreeNode, func: Union[Callable, None], path: Path) -> dict:
        count_weights = _compute_weighted_counts(node.child_tree_sizes)
        spec = {
            "type": self.NESTED,
            "fields": self.to_spec(node.subtree.root, func, path),  # type: ignore
        }
        if len(count_weights) > 1:
            spec["config"] = {"count": count_weights, "as_list": True}
        else:
            spec["config"] = {"as_list": True}
        return spec

    def _child_to_spec(self, child: _TreeNode, func: Union[Callable, None], path: Path) -> Union[list, dict]:
        if child.has_nested_children():
            return self._nested_child_to_spec(child, func, path)

        if child.is_leaf():
            return func(child.key, child.values, path) if func else child.values

        return {"type": self.NESTED, "fields": self.to_spec(child, func, path)}


def _compute_weighted_counts(counts: list) -> dict:
    """Weights of the sizes of nested lists, keyed by the size as a string."""
    total_counts = len(counts)
    count_freq = Counter(counts)
    return {str(k): v / total_counts for k, v in count_freq.items()}


def process_records(records: List[Dict[str, Any]], func: Union[Callable, None] = None) -> dict:
    """
    Builds the tree for the records and converts it to a Data Spec.

    Args:
        records: list of example records
        func: function of (key, values, path) that returns the spec for a leaf
    """
    if not isinstance(records, list) or not isinstance(records[0], dict):
        raise ValueError("Expected List of Dictionaries to infer data from")
    tree = _Tree()
    for data in records:
        tree.insert(data)

    return tree.to_spec(func=func)
