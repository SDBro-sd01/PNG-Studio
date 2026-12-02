# PNG Studio

### Modern PNG Image Editor & Batch Processing Desktop Application

PNG Studio is a desktop image editing application developed to simplify everyday PNG image management and editing tasks.

It provides interactive cropping, image resizing, batch processing, file renaming, image previews, and editing history through a modern graphical user interface.

The application focuses on maintaining image quality, preserving transparency, and making multiple image operations easier and more efficient.

## About This Project

PNG Studio is an independently developed personal software project.

I created this application based on my own interest in software development and the idea of building a practical image editing tool with useful everyday features.

It was not developed as a university assignment or academic research project.

## Current Features

### Image Import & Management
- Import multiple PNG images.
- Manage imported images in a single workspace.
- Display image previews.
- Show image dimensions and file information.
- Preserve PNG transparency.
- Display transparent areas using a checkerboard background.
- Select individual or multiple images.
- Remove images from the working list without deleting their original files.

### Interactive Image Cropping
- Interactive crop selection.
- Drag, move, and resize crop boundaries.
- Crop using adjustable selection handles.
- Built-in aspect ratio presets:
  - Free
  - Original
  - 1:1
  - 4:3
  - 3:4
  - 3:2
  - 2:3
  - 16:9
  - 9:16
- Apply cropping using precise X, Y, Width, and Height values.

### Image Resizing
- Resize individual images.
- Batch resize multiple selected images.
- Resize using pixel dimensions.
- Resize using percentage values.
- Lock or unlock aspect ratio.
- Preserve individual aspect ratios during batch resizing.

### File Renaming
- Rename individual PNG files.
- Batch rename multiple selected images.
- Automatically generate sequential file names.
- Handle existing file names safely.

### Editing & Exporting
- Undo and Redo editing operations.
- Revert an image to its original imported state.
- Save edited images.
- Save a copy without overwriting the original.
- Export selected images to another folder.
- Save or export multiple checked images.
- Confirm potentially destructive save operations.

### Image Preview & Navigation
- Zoom in and zoom out.
- Pan around images.
- Fit images to the viewing area.
- View images at actual size.
- Interactive crop preview.

### User Interface
- Modern desktop graphical interface.
- Dark and Light themes.
- Keyboard shortcuts.
- Background image processing.
- Optimized image preview rendering.
- Editing history management.

## Technologies Used
- Python
- Tkinter
- CustomTkinter
- Pillow (PIL)
- Python ThreadPoolExecutor
- Python Threading
- Python Standard Libraries

## Installation

Install the required Python packages:

    pip install customtkinter pillow

## Running the Application

    python main_optimized.py

## Future Enhancements

PNG Studio will continue to evolve with additional image editing capabilities and workflow improvements.

Planned and potential future enhancements include:

- Additional image format support.
- Image format conversion tools.
- Advanced image adjustment controls.
- Brightness, contrast, and color adjustment options.
- Additional cropping and resizing presets.
- More advanced batch processing features.
- Image processing presets.
- Improved image comparison tools.
- Enhanced performance for large images.
- Additional keyboard shortcuts and customization options.
- Further UI and usability improvements.

Additional technologies and image processing libraries may be explored as the application develops.

These are planned improvements and are not all implemented in the current version.

## Project Goals

The main goal of PNG Studio is to create a simple, efficient, and reliable desktop application for PNG image editing and batch image management.

Development is ongoing, with a focus on performance, usability, and practical functionality.
