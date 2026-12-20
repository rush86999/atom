// LAYOUT COMPONENT
import React, { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/router';
import { Menu } from 'lucide-react';
import Sidebar from './Sidebar';
import NotificationsBell from './NotificationsBell';
import GraduationCelebration from '../notifications/GraduationCelebration';
import { OnboardingWizardHost } from '../Onboarding/OnboardingWizardHost';
import { Button } from '../ui/button';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '../ui/sheet';
import { cn } from '../../lib/utils';

export interface LayoutProps {
  children: React.ReactNode;
  className?: string;
}

const Layout: React.FC<LayoutProps> = ({ children, className = '' }) => {
  const router = useRouter();
  const mainRef = useRef<HTMLElement>(null);
  const [navOpen, setNavOpen] = useState(false);

  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0, left: 0 });
  }, [router.asPath]);

  // Close the mobile drawer whenever navigation completes (including
  // redirects and browser back/forward). Radix unmounts the drawer's
  // Sidebar while closed, so only the CSS-hidden desktop copy stays mounted
  // on narrow viewports.
  useEffect(() => {
    setNavOpen(false);
  }, [router.asPath]);

  // Close the mobile drawer when the viewport reaches the desktop layout.
  useEffect(() => {
    const handleResize = () => {
      if (window.innerWidth >= 1024) {
        setNavOpen(false);
      }
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  return (
    <div className="flex h-screen bg-background overflow-hidden">
      {/* Desktop sidebar: hidden below lg with CSS only (matches Sidebar's
          own 1024px breakpoint) so desktop presentation is unchanged. */}
      <Sidebar className="hidden lg:flex" />

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col overflow-hidden">
        {/* P2.2 — Top bar with navigation trigger (mobile) and notification
            bell. Sticky + thin so it doesn't eat into the main canvas real
            estate. */}
        <div className="flex items-center justify-between lg:justify-end gap-2 px-3 py-2 sm:px-4 border-b border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900">
          <Sheet open={navOpen} onOpenChange={setNavOpen}>
            <SheetTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-11 w-11 shrink-0 lg:hidden"
                aria-label="Open navigation menu"
              >
                <Menu className="h-5 w-5" aria-hidden="true" />
              </Button>
            </SheetTrigger>
            <SheetContent
              side="left"
              className="w-72 max-w-[85vw] overflow-hidden p-0 [&>button]:z-50 [&>button]:right-2 [&>button]:top-2 [&>button]:flex [&>button]:h-11 [&>button]:w-11 [&>button]:items-center [&>button]:justify-center [&>button]:rounded-lg [&>button]:opacity-100"
            >
              <SheetHeader className="sr-only">
                <SheetTitle>Navigation</SheetTitle>
                <SheetDescription>Main navigation menu</SheetDescription>
              </SheetHeader>
              <div
                className="h-full"
                onClick={(event) => {
                  // Preserve modified/middle clicks and links that open or
                  // download elsewhere. Close for ordinary current-tab links,
                  // even if they point at the current route (asPath would not
                  // change).
                  if (
                    event.button !== 0 ||
                    event.metaKey ||
                    event.ctrlKey ||
                    event.shiftKey ||
                    event.altKey ||
                    !(event.target instanceof Element)
                  ) {
                    return;
                  }
                  const link = event.target.closest('a[href]');
                  if (!link) {
                    return;
                  }
                  const linkTarget = link.getAttribute('target')?.trim().toLowerCase();
                  if (
                    link.hasAttribute('download') ||
                    (linkTarget && linkTarget !== '_self')
                  ) {
                    return;
                  }
                  setNavOpen(false);
                }}
              >
                <Sidebar forceExpanded className="h-full w-full border-r-0" />
              </div>
            </SheetContent>
          </Sheet>
          <NotificationsBell />
        </div>
        <main ref={mainRef} className={cn("flex-1 overflow-y-auto p-4 sm:p-6", className)}>
          {children}
        </main>
      </div>

      {/* P2.3 — graduation celebration toast. Mounts globally via Layout so a
          promotion triggered on any page surfaces on the next app mount. */}
      <GraduationCelebration />

      {/* First-run onboarding wizard (welcome → profile → AI provider →
          ready). Self-hosted; renders nothing when not applicable. */}
      <OnboardingWizardHost />
    </div>
  );
};

export default Layout;
export { Layout };
// END LAYOUT COMPONENT
