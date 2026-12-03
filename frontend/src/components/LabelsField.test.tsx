// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { LabelsField } from './LabelsField';

afterEach(cleanup);

it('lets a comma be typed and tidies the list on blur', () => {
  const onChange = vi.fn();
  function Harness() {
    const [labels, setLabels] = useState(['billing']);
    return (
      <LabelsField
        value={labels}
        disabled={false}
        onChange={(next) => {
          onChange(next);
          setLabels(next);
        }}
      />
    );
  }
  render(<Harness />);
  const input = screen.getByLabelText<HTMLInputElement>(/labels/i);
  fireEvent.change(input, { target: { value: 'billing,' } });
  expect(input.value).toBe('billing,');
  fireEvent.change(input, { target: { value: 'billing, refund ,' } });
  expect(onChange).toHaveBeenLastCalledWith(['billing', 'refund']);
  fireEvent.blur(input);
  expect(input.value).toBe('billing, refund');
});
