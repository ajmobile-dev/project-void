#!/usr/bin/env python
import time
import numpy as np
from matplotlib.lines import Line2D
import matplotlib.pyplot as plt

class _view():
    def __init__(self):
        plt.ion()
        # 2. Create initial data and plot
        self.x = np.linspace(0, 10, 100)
        self.y = np.sin(self.x)
        self.fig, self.ax = plt.subplots()
        self.plx: list[Line2D] = self.ax.plot(self.x, self.y, 'b-', lw=2)
        self.line = self.plx[0]
        self.ax.set_title('On-Demand Update Example')
        # Show the window without blocking
        plt.show()
        # 3. Update the plot on demand later (e.g., inside an event or function)
        self.line.set_ydata(np.cos(self.x))  # Update the y-values
        # Rescale limits if data range changes
        self.ax.relim()
        self.ax.autoscale_view()
        # Redraw and flush the GUI events
        self.fig.canvas.draw()
        self.fig.canvas.flush_events()



    def update(self,value:float):
        self.line.set_ydata(np.cos( self.x * value ))  # Update the y-values
        self.ax.relim()
        self.ax.autoscale_view()
        self.fig.canvas.draw()
        self.fig.canvas.flush_events()

