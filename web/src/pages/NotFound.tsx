import { Link } from '../router';
import { EmptyState } from '../ui';

export function NotFound() {
  return (
    <EmptyState title="Page not found">
      <p class="muted">
        <Link href="/">Back to your apps</Link>
      </p>
    </EmptyState>
  );
}
