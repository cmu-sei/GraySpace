import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { placeTip, Tip } from './Tip';

const VIEWPORT = { width: 1000, height: 800 };
const BUBBLE = { width: 280, height: 40 };
const icon = (left: number, top: number) => ({ left, top, width: 10, height: 14 });

describe('placing a tooltip', () => {
  it('centres it above the icon', () => {
    expect(placeTip(icon(500, 300), BUBBLE, VIEWPORT)).toEqual({ left: 365, top: 254 });
  });

  it('keeps it inside the right edge', () => {
    expect(placeTip(icon(980, 300), BUBBLE, VIEWPORT)).toEqual({ left: 712, top: 254 });
  });

  it('keeps it inside the left edge', () => {
    expect(placeTip(icon(4, 300), BUBBLE, VIEWPORT)).toEqual({ left: 8, top: 254 });
  });

  it('goes below the icon when there is no room above', () => {
    expect(placeTip(icon(500, 30), BUBBLE, VIEWPORT)).toEqual({ left: 365, top: 50 });
  });

  it('starts at the left margin when the viewport is narrower than the bubble', () => {
    expect(placeTip(icon(100, 300), BUBBLE, { width: 200, height: 800 }).left).toBe(8);
  });
});

describe('a tooltip', () => {
  const bubble = () => document.querySelector('.gs-tip-bubble');

  it('shows its text on the body while the icon has focus', () => {
    render(<div style={{ overflow: 'hidden' }}><Tip text="Checked over SSH" /></div>);
    const note = screen.getByRole('note', { name: 'Checked over SSH' });
    expect(bubble()).toBeNull();
    fireEvent.focus(note);
    expect(bubble()).toHaveTextContent('Checked over SSH');
    expect(bubble()!.parentElement).toBe(document.body);
    fireEvent.blur(note);
    expect(bubble()).toBeNull();
  });

  it('shows on hover and closes on Escape, on leaving and on resize', () => {
    render(<Tip text="Checked over SSH" />);
    const note = screen.getByRole('note');
    fireEvent.mouseEnter(note);
    expect(bubble()).not.toBeNull();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(bubble()).toBeNull();
    fireEvent.mouseEnter(note);
    fireEvent.mouseLeave(note);
    expect(bubble()).toBeNull();
    fireEvent.mouseEnter(note);
    fireEvent(window, new Event('resize'));
    expect(bubble()).toBeNull();
  });

  it('closes when the page scrolls under the pointer, and follows an icon that has focus', () => {
    render(<Tip text="Checked over SSH" />);
    const note = screen.getByRole('note');
    fireEvent.mouseEnter(note);
    fireEvent.scroll(document);
    expect(bubble()).toBeNull();
    act(() => note.focus());
    expect(bubble()).not.toBeNull();
    fireEvent.scroll(document);
    expect(bubble()).not.toBeNull();
  });
});
