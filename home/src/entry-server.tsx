import { StrictMode } from 'react'
import { renderToString } from 'react-dom/server'
import App from './App'

/** Build-time render so crawlers and slow phones get the full page as HTML before any JavaScript runs. */
export function render() {
  return renderToString(<StrictMode><App /></StrictMode>)
}
