import { useRef } from "react";

let counter = 0;

/**
 * Stable React keys for an editable list whose items have no unique field.
 * Keys live in a ref parallel to the list (never sent to the API): growth
 * appends fresh keys, shrinkage truncates, and `removeKey(i)` must be called
 * when item i is removed so the remaining rows keep their identity.
 */
export function useRowKeys(length: number) {
  const ref = useRef<string[]>([]);
  const keys = ref.current;
  while (keys.length < length) keys.push(`row-${++counter}`);
  if (keys.length > length) keys.length = length;
  const removeKey = (i: number) => {
    keys.splice(i, 1);
  };
  return { keys, removeKey };
}
