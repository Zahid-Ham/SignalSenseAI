import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '@/App.jsx';

describe('Landing page — Command 01', () => {
  it('renders hero, benefit strip, and problem section with verified numbers', () => {
    render(<App />);

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      /Collect Less Noise\.Preserve MoreIntelligence\./i
    );
    expect(screen.getByRole('heading', { name: /Modern Systems Generate/i })).toBeInTheDocument();

    // Verified hero preview KPIs & absence of fabricated 1.58M count
    expect(screen.getAllByText('$239.91').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('$200.00')).toBeInTheDocument();
    expect(screen.getByText('119.95%')).toBeInTheDocument();
    expect(screen.getByText('Completed Evaluations')).toBeInTheDocument();
    expect(screen.queryByText(/1\.58M/i)).not.toBeInTheDocument();

    // Verified Frame 02 measured log-overload comparison
    expect(screen.getByText('647')).toBeInTheDocument();
    expect(screen.getByText('305')).toBeInTheDocument();
    expect(screen.getAllByText('342').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('47.14%')).toBeInTheDocument();
    expect(screen.getByText('A Smarter Observability Approach')).toBeInTheDocument();
  });

  it('supports Product dropdown toggle and Escape dismissal', async () => {
    const user = userEvent.setup();
    render(<App />);

    const productBtn = screen.getByRole('button', { name: /Product/i });
    expect(productBtn).toHaveAttribute('aria-expanded', 'false');

    await user.click(productBtn);
    expect(productBtn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('menuitem', { name: /The Noise Problem/i })).toBeInTheDocument();

    await user.keyboard('{Escape}');
    expect(productBtn).toHaveAttribute('aria-expanded', 'false');
  });

  it('toggles accessible mobile navigation menu', async () => {
    const user = userEvent.setup();
    render(<App />);

    const toggle = screen.getByRole('button', { name: /Open navigation menu/i });
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('navigation', { name: /Mobile navigation/i })).toBeInTheDocument();

    await user.keyboard('{Escape}');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
  });
});
