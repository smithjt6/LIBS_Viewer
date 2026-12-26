import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { initDesktopSession } from './api/desktop';
import { App } from './App';
import './styles.css';

async function bootstrap() {
  await initDesktopSession();
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void bootstrap();
