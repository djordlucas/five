import { useEffect } from 'preact/hooks';
import { LocationProvider, Route, Router } from 'preact-iso';
import { Shell } from './components/Shell';
import { startEvents, startPolling, stopEvents, stopPolling } from './live';
import { Chat } from './pages/Chat';
import { Config } from './pages/Config';
import { Events } from './pages/Events';
import { Library } from './pages/Library';
import { NotFound } from './pages/NotFound';
import { Work } from './pages/Work';

export function App() {
  useEffect(() => {
    startPolling();
    void startEvents();
    return () => {
      stopPolling();
      stopEvents();
    };
  }, []);

  return (
    <LocationProvider>
      <Shell>
        <Router>
          <Route path="/" component={Chat} />
          <Route path="/work" component={Work} />
          <Route path="/events" component={Events} />
          <Route path="/config" component={Config} />
          <Route path="/library" component={Library} />
          <Route default component={NotFound} />
        </Router>
      </Shell>
    </LocationProvider>
  );
}
